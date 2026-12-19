from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import Http404, JsonResponse
from django.urls import reverse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from orders.models import Order, OrderItem
from payments import payswitch, services as payment_services
from payments.payswitch import configured as payswitch_configured

from . import codes, services, settlements
from .forms import AssignForm, BookingForm, BusinessApplyForm, QuoteForm, StatusForm, TrackForm
from .maps import parcel_map
from .models import BusinessAccount, Hub, Invoice, Parcel, Rate, Rider
from .pricing import NoRate, quote_from

S = Parcel.Status


# ---- Who may do what ---------------------------------------------------------------

def is_dispatcher(user):
    return user.is_authenticated and user.is_staff and user.has_perm("parcels.dispatch_parcel")


def active_rider(user):
    rider = getattr(user, "rider", None) if user.is_authenticated else None
    return rider if rider and rider.is_active else None


def active_officer(user):
    """The user's pickup station officer record, if they run an active station."""
    officer = getattr(user, "station_officer", None) if user.is_authenticated else None
    if officer and officer.is_active and officer.hub.is_active and officer.hub.is_pickup_station:
        return officer
    return None


def can_manage(user, parcel):
    rider = active_rider(user)
    return is_dispatcher(user) or (rider is not None and parcel.rider_id == rider.pk)


def can_view(user, parcel):
    return user.is_authenticated and (parcel.sender_id == user.pk or can_manage(user, parcel))


def dispatcher_required(view):
    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not is_dispatcher(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapper


# ---- Public pages ------------------------------------------------------------------

def landing(request):
    quote_form = QuoteForm(request.GET if "delivery_city" in request.GET else None)
    result = None
    if quote_form.is_bound and quote_form.is_valid():
        try:
            result = quote_from(quote_form.cleaned_data)
        except NoRate:
            messages.error(request, "Sorry, we don't deliver on that route yet.")
    return render(request, "parcels/landing.html", {
        "quote_form": quote_form,
        "result": result,
        "track_form": TrackForm(),
        "rates": Rate.objects.all(),
        "hubs": Hub.objects.filter(is_active=True),
        "pickup_fee": settings.PARCEL_PICKUP_FEE,
    })


def quote_json(request):
    """Live price for the booking form. Prices are always worked out again when the parcel is booked."""
    form = QuoteForm(request.GET)
    if not form.is_valid():
        return JsonResponse({"ok": False, "errors": form.errors.get_json_data()})
    try:
        q = quote_from(form.cleaned_data)
    except NoRate:
        return JsonResponse({"ok": False, "errors": {"__all__": [{"message": "We don't deliver on this route yet."}]}})
    return JsonResponse({"ok": True, **q.as_dict()})


def track(request):
    form = TrackForm(request.GET or None)
    if form.is_valid():
        return redirect("parcels:track_number", number=form.cleaned_data["number"])
    return render(request, "parcels/track.html", {"track_form": form})


def track_number(request, number):
    parcel = Parcel.objects.select_related("rider").filter(tracking_number=number.upper()).first()
    if parcel is None:
        form = TrackForm(initial={"number": number})
        return render(request, "parcels/track.html", {"track_form": form, "not_found": number}, status=404)
    events = list(parcel.events.filter(is_public=True))
    return render(request, "parcels/track.html", {
        "track_form": TrackForm(initial={"number": parcel.tracking_number}),
        "parcel": parcel,
        "events": events,
        "map_data": parcel_map(parcel, events),  # approximate: this page is public
        "steps": _progress(parcel),
        "is_mine": can_view(request.user, parcel),
    })


def _live_json(parcel, precise):
    data = parcel_map(parcel, [], precise=precise) or {}
    return JsonResponse({"live": data.get("live"), "status": parcel.status})


def track_live(request, number):
    """The rider's live position for the public tracking map (rounded to about 1 km)."""
    parcel = get_object_or_404(Parcel.objects.select_related("rider"), tracking_number=number.upper())
    return _live_json(parcel, precise=can_view(request.user, parcel))


def _progress(parcel):
    """The five-step progress bar on the tracking page (the fourth step is the station for pickup parcels)."""
    order = [S.BOOKED, S.PICKED_UP, S.IN_TRANSIT, S.AT_STATION if parcel.to_station else S.OUT_FOR_DELIVERY, S.DELIVERED]
    position = {S.AWAITING_PAYMENT: -1, S.FAILED_ATTEMPT: 3, S.RETURNED: 3, S.CANCELLED: -1,
                S.OUT_FOR_DELIVERY: 2 if parcel.to_station else 3}.get(parcel.status)
    if position is None:
        position = order.index(parcel.status)
    labels = {S.DELIVERED: "Collected"} if parcel.to_station else {}
    return [{"label": labels.get(s, Parcel.Status(s).label), "done": i <= position, "current": i == position}
            for i, s in enumerate(order)]


# ---- Senders -----------------------------------------------------------------------

def _marketplace_items(request, number):
    """For 'Ship with Wanzam Parcels': the vendor's accepted items in that order not already in a parcel."""
    store = request.user.store_or_none
    if not (store and store.is_approved):
        raise PermissionDenied
    order = get_object_or_404(Order.objects.filter(items__store=store).distinct(), number=number)
    in_a_parcel = Q(parcels__status__in=[s for s in S.values if s not in (S.CANCELLED, S.RETURNED)])
    items = list(order.items.filter(store=store, status=OrderItem.Status.PROCESSING).exclude(in_a_parcel))
    return store, order, items


@login_required
def book(request):
    user = request.user
    store = order = None
    items = []
    if request.GET.get("order"):
        store, order, items = _marketplace_items(request, request.GET["order"])
        if order.status == Order.Status.CANCELLED or not items:
            messages.info(request, "Accept the items first. Items that already have a parcel can't be sent again.")
            return redirect("stores:order_detail", number=order.number)

    initial = _booking_initial(request, user, store, order, items)
    business = services.business_for(user) if order is None else None
    form = BookingForm(request.POST or None, initial=initial, marketplace=order is not None, business=business)
    if request.method == "POST" and form.is_valid():
        parcel = form.save(commit=False)
        if order is not None:
            parcel.payment_method = Parcel.PaymentMethod.MARKETPLACE
            parcel.order, parcel.store = order, store
        try:
            parcel = services.book(parcel, by=user, order_items=items)
        except NoRate:
            messages.error(request, "Sorry, we don't deliver on that route yet.")
        except services.BookingError as exc:
            messages.error(request, str(exc))
        else:
            if parcel.status == S.AWAITING_PAYMENT:
                return redirect("parcels:pay", number=parcel.tracking_number)
            messages.success(request, f"Parcel booked! Your tracking number is {parcel.tracking_number}.")
            return redirect(parcel)
    return render(request, "parcels/book.html", {
        "form": form, "order": order, "store": store, "items": items,
        "pickup_fee": settings.PARCEL_PICKUP_FEE,
        "hub_data": {h.pk: {"city": h.city, "region": h.region} for h in Hub.objects.filter(is_active=True)},
    })


def _booking_initial(request, user, store, order, items):
    if order is not None:
        return {
            "sender_name": store.name, "sender_phone": store.phone or user.phone,
            "sender_email": store.email or user.email, "pickup_city": store.city,
            "receiver_name": order.full_name, "receiver_phone": order.phone,
            "delivery_address": order.address, "delivery_city": order.city, "delivery_region": order.region,
            "description": ", ".join(f"{i.quantity} x {i.product_name}" for i in items)[:200],
            "declared_value": sum(i.line_total for i in items), "instructions": order.notes[:200],
            "pickup_method": Parcel.PickupMethod.PICKUP,
            # The customer chose to collect at a pickup station.
            **({"delivery_method": Parcel.DeliveryMethod.STATION, "delivery_hub": order.pickup_station_id,
                "delivery_address": ""} if order.pickup_station_id else {}),
        }
    initial = {"sender_name": user.get_full_name(), "sender_phone": user.phone, "sender_email": user.email}
    last = user.parcels.filter(order__isnull=True).first()
    if last:  # most people send from the same place
        initial.update(
            sender_name=last.sender_name, sender_phone=last.sender_phone, pickup_method=last.pickup_method,
            dropoff_hub=last.dropoff_hub_id, pickup_address=last.pickup_address,
            pickup_city=last.pickup_city, pickup_region=last.pickup_region,
        )
    # Carry over what was typed into the price checker.
    for key in ("pickup_city", "pickup_region", "delivery_city", "delivery_region", "size", "weight_kg"):
        if request.GET.get(key):
            initial[key] = request.GET[key]
    return initial


@login_required
def my_parcels(request):
    parcels = request.user.parcels.select_related("rider__user")
    status = request.GET.get("status", "")
    if status == "active":
        parcels = parcels.exclude(status__in=Parcel.FINISHED)
    page = Paginator(parcels, 20).get_page(request.GET.get("page"))
    return render(request, "parcels/list.html", {"page": page, "status": status})


@login_required
def detail(request, number):
    parcel = get_object_or_404(Parcel.objects.select_related("rider__user", "dropoff_hub", "order"), tracking_number=number)
    if not can_view(request.user, parcel):
        raise Http404
    events = list(parcel.events.filter(is_public=True))
    return render(request, "parcels/detail.html", {
        "parcel": parcel,
        "events": events,
        "map_data": parcel_map(parcel, events, precise=True),
        "steps": _progress(parcel),
        "can_manage": can_manage(request.user, parcel),
        "online_on": payswitch_configured(),
    })


@login_required
@require_POST
def cancel(request, number):
    parcel = get_object_or_404(Parcel, tracking_number=number, sender=request.user)
    if not parcel.can_cancel:
        messages.error(request, "This parcel can no longer be cancelled. Please contact us.")
    else:
        services.cancel(parcel, by=request.user, reason="Cancelled by the sender.")
        messages.success(request, f"Parcel {parcel.tracking_number} was cancelled.")
    return redirect(parcel)


@login_required
def pay(request, number):
    """Send the sender to PaySwitch to pay for a parcel."""
    parcel = get_object_or_404(Parcel, tracking_number=number, sender=request.user)
    if parcel.status != S.AWAITING_PAYMENT or parcel.is_paid:
        return redirect(parcel)
    if payment_services.check_recent(parcel):
        messages.success(request, "Your earlier payment went through. Your parcel is booked.")
        return redirect(parcel)
    try:
        return redirect(payment_services.start_checkout(request, parcel=parcel))
    except payswitch.PaySwitchError as exc:
        messages.error(request, f"Online payment could not start: {exc}")
        return redirect(parcel)


@login_required
def label(request, number):
    parcel = get_object_or_404(Parcel.objects.select_related("dropoff_hub"), tracking_number=number)
    if not can_view(request.user, parcel):
        raise Http404
    track_url = request.build_absolute_uri(parcel.get_tracking_url())
    return render(request, "parcels/label.html", {
        "parcel": parcel, "track_url": track_url,
        "qr": codes.qr_svg(track_url), "barcode": codes.barcode_svg(parcel.tracking_number),
    })


# ---- Dispatch desk and riders ------------------------------------------------------

MAX_SHEETS = 100  # per print run


@dispatcher_required
def dispatch_sheets(request):
    """Full-page dispatch sheets for staff to print and send with the parcels: ?n=<tracking>&n=<tracking>..."""
    numbers = [n.strip().upper() for n in request.GET.getlist("n") if n.strip()][:MAX_SHEETS]
    parcels = list(
        Parcel.objects.filter(tracking_number__in=numbers)
        .select_related("dropoff_hub", "rider__user", "order", "store")
        .prefetch_related("order_items")
    )
    if not parcels:
        raise Http404("No parcels to print.")
    order = {n: i for i, n in enumerate(numbers)}
    parcels.sort(key=lambda p: order.get(p.tracking_number, 0))
    for p in parcels:
        manage_url = request.build_absolute_uri(reverse("parcels:manage", args=[p.tracking_number]))
        p.sheet_qr = codes.qr_svg(manage_url)
        p.sheet_barcode = codes.barcode_svg(p.tracking_number)
    return render(request, "parcels/dispatch_sheets.html", {"parcels": parcels, "printed_by": request.user})


@dispatcher_required
def dispatch(request):
    parcels = Parcel.objects.select_related("rider__user", "dropoff_hub")
    view = request.GET.get("view", "active")
    if view == "active":
        parcels = parcels.filter(status__in=Parcel.ACTIVE)
    elif view == "unassigned":
        parcels = parcels.filter(status__in=Parcel.ACTIVE, rider__isnull=True)
    elif view in S.values:
        parcels = parcels.filter(status=view)
    q = request.GET.get("q", "").strip()
    if q:
        parcels = parcels.filter(
            Q(tracking_number__icontains=q) | Q(sender_name__icontains=q) | Q(receiver_name__icontains=q)
            | Q(sender_phone__icontains=q) | Q(receiver_phone__icontains=q)
            | Q(pickup_city__icontains=q) | Q(delivery_city__icontains=q)
        )
    today = timezone.localdate()
    counts = Parcel.objects.aggregate(
        to_collect=Count("pk", filter=Q(status=S.BOOKED)),
        moving=Count("pk", filter=Q(status__in=[S.PICKED_UP, S.IN_TRANSIT, S.OUT_FOR_DELIVERY])),
        problems=Count("pk", filter=Q(status=S.FAILED_ATTEMPT)),
        delivered_today=Count("pk", filter=Q(status=S.DELIVERED, delivered_at__date=today)),
        unassigned=Count("pk", filter=Q(status__in=Parcel.ACTIVE, rider__isnull=True)),
    )
    page = Paginator(parcels, 25).get_page(request.GET.get("page"))
    return render(request, "parcels/manage/list.html", {
        "page": page, "view": view, "q": q, "counts": counts, "statuses": S.choices, "desk": True,
    })


@login_required
def rider_jobs(request):
    rider = active_rider(request.user)
    if rider is None:
        raise PermissionDenied
    parcels = rider.parcels.filter(status__in=Parcel.ACTIVE).select_related("dropoff_hub")
    page = Paginator(parcels, 50).get_page(request.GET.get("page"))
    return render(request, "parcels/manage/list.html", {
        "page": page, "rider": rider, "desk": False, "money": settlements.summary(rider),
    })


@login_required
def station_desk(request):
    """A pickup station officer's page: parcels on their way, waiting for collection, and handed over today."""
    officer = active_officer(request.user)
    if officer is None:
        raise PermissionDenied
    hub = officer.hub
    here = Parcel.objects.filter(delivery_hub=hub, delivery_method=Parcel.DeliveryMethod.STATION)
    q = request.GET.get("q", "").strip()

    if request.method == "POST":
        parcel = get_object_or_404(here, tracking_number=request.POST.get("number", ""))
        action = request.POST.get("action")
        try:
            if action == "receive":
                services.advance(parcel, S.AT_STATION, by=request.user, officer=officer, location=hub.city)
                messages.success(request, f"{parcel.tracking_number} received. We've texted {parcel.receiver_name} to collect it.")
            elif action == "handover":
                if parcel.status != S.AT_STATION:
                    raise ValueError("Receive the parcel at the station before handing it over.")
                if not request.POST.get("checked"):
                    raise ValueError("Check the person's ID and phone number, then tick the box.")
                due = parcel.cash_at_delivery
                if due and not request.POST.get("cash_taken"):
                    raise ValueError(f"Collect {settings.CURRENCY_SYMBOL} {due:,.2f} in cash first, then tick the box.")
                services.advance(parcel, S.DELIVERED, by=request.user, officer=officer, location=hub.city,
                                 received_by=request.POST.get("received_by", ""))
                messages.success(request, f"{parcel.tracking_number} handed over to {request.POST.get('received_by', '').strip()}.")
            else:
                raise ValueError("Unknown action.")
        except ValueError as exc:
            messages.error(request, f"{parcel.tracking_number}: {exc}")
        back = reverse("parcels:station")
        return redirect(f"{back}?q={q}" if q else back)

    if q:
        here = here.filter(
            Q(tracking_number__icontains=q) | Q(receiver_name__icontains=q) | Q(receiver_phone__icontains=q)
            | Q(order__number__icontains=q)
        )
    here = here.select_related("order")
    return render(request, "parcels/manage/station.html", {
        "officer": officer, "hub": hub, "q": q,
        "waiting": here.filter(status=S.AT_STATION).order_by("updated_at"),
        "coming": here.filter(status__in=[S.BOOKED, S.PICKED_UP, S.IN_TRANSIT, S.OUT_FOR_DELIVERY]).order_by("created_at"),
        "collected": here.filter(status=S.DELIVERED, delivered_at__date=timezone.localdate()).order_by("-delivered_at"),
        "money": settlements.officer_summary(officer),
    })


@login_required
@require_POST
def rider_location(request):
    """The rider's phone reports where they are (only while they've switched sharing on)."""
    rider = active_rider(request.user)
    if rider is None:
        raise PermissionDenied
    try:
        lat, lng = float(request.POST["lat"]), float(request.POST["lng"])
    except (KeyError, TypeError, ValueError):
        return JsonResponse({"ok": False}, status=400)
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return JsonResponse({"ok": False}, status=400)
    Rider.objects.filter(pk=rider.pk).update(
        live_latitude=round(lat, 6), live_longitude=round(lng, 6), live_at=timezone.now()
    )
    return JsonResponse({"ok": True})


@login_required
@require_POST
def rider_location_stop(request):
    rider = active_rider(request.user)
    if rider is None:
        raise PermissionDenied
    Rider.objects.filter(pk=rider.pk).update(live_latitude=None, live_longitude=None, live_at=None)
    return JsonResponse({"ok": True})


@login_required
def manage(request, number):
    parcel = get_object_or_404(
        Parcel.objects.select_related("rider__user", "dropoff_hub", "sender", "order", "store"), tracking_number=number
    )
    if not can_manage(request.user, parcel):
        raise PermissionDenied
    dispatcher = is_dispatcher(request.user)
    status_form = StatusForm(initial={"location": parcel.delivery_city if parcel.status == S.OUT_FOR_DELIVERY else ""})
    assign_form = AssignForm(initial={"rider": parcel.rider_id})

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "assign" and dispatcher:
            assign_form = AssignForm(request.POST)
            if assign_form.is_valid():
                services.assign(parcel, assign_form.cleaned_data["rider"], by=request.user)
                messages.success(request, "Rider updated.")
                return redirect("parcels:manage", number=number)
        elif action == "cancel" and dispatcher:
            try:
                services.cancel(parcel, by=request.user, reason=request.POST.get("reason", "").strip())
                messages.success(request, "Parcel cancelled.")
            except ValueError as exc:
                messages.error(request, str(exc))
            return redirect("parcels:manage", number=number)
        elif action == "status":
            status_form = StatusForm(request.POST, request.FILES)
            if status_form.is_valid():
                d = status_form.cleaned_data
                try:
                    services.advance(
                        parcel, d["status"], by=request.user, note=d["note"], location=d["location"],
                        received_by=d["received_by"], proof_photo=d["proof_photo"], rider=active_rider(request.user),
                        latitude=d["latitude"], longitude=d["longitude"],
                    )
                except ValueError as exc:
                    messages.error(request, str(exc))
                else:
                    messages.success(request, f"{parcel.tracking_number}: {Parcel.Status(d['status']).label}.")
                    if not dispatcher and d["status"] in (S.DELIVERED, S.RETURNED):
                        return redirect("parcels:rider_jobs")
                    return redirect("parcels:manage", number=number)

    # Station parcels are received and handed over by the station officer (on the station page), not here.
    next_steps = [s for s in parcel.allowed_next() if s not in (S.BOOKED, S.CANCELLED, S.AT_STATION)
                  and not (parcel.to_station and s == S.DELIVERED)]
    events = list(parcel.events.select_related("created_by"))
    return render(request, "parcels/manage/detail.html", {
        "parcel": parcel,
        "events": events,
        "map_data": parcel_map(parcel, events, precise=True),
        "dispatcher": dispatcher,
        "status_form": status_form,
        "assign_form": assign_form,
        "next_steps": [(s, Parcel.Status(s).label) for s in next_steps],
    })



# ---- Business accounts -------------------------------------------------------------

@login_required
def business(request):
    """Apply for a business account, or see it: what's not billed yet and the invoices."""
    account = request.user.business_accounts.first()
    if account is None:
        form = BusinessApplyForm(request.POST or None, initial={
            "contact_name": request.user.get_full_name(), "email": request.user.email, "phone": request.user.phone,
        })
        if request.method == "POST" and form.is_valid():
            account = form.save()
            account.members.add(request.user)
            messages.success(request, "Thanks! We'll review your business account and let you know.")
            return redirect("parcels:business")
        return render(request, "parcels/business.html", {"form": form})
    unbilled = account.unbilled()
    return render(request, "parcels/business.html", {
        "account": account,
        "unbilled_total": unbilled.aggregate(s=Sum("total"))["s"] or 0,
        "unbilled_count": unbilled.count(),
        "invoices": account.invoices.all()[:24],
        "owed": account.owed(),
    })


@login_required
def invoice(request, number):
    inv = get_object_or_404(Invoice.objects.select_related("account"), number=number)
    staff = request.user.is_staff and request.user.has_perm("parcels.view_invoice")
    if not (staff or inv.account.members.filter(pk=request.user.pk).exists()):
        raise Http404
    return render(request, "parcels/invoice.html", {
        "invoice": inv, "parcels": inv.parcels.order_by("created_at"),
    })

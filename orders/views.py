from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from cart.cart import Cart

from . import notifications
from .forms import CheckoutForm
from .models import DeliveryRate, Order, OrderItem
from .pricing import totals
from .services import CheckoutError, place_order


def _shown_subtotal(request):
    """The subtotal printed on the checkout page the customer submitted (None if missing or garbled)."""
    try:
        return Decimal(request.POST.get("expected_subtotal", ""))
    except (InvalidOperation, ValueError):
        return None


@login_required
def checkout(request):
    cart = Cart(request)
    lines = cart.lines()
    if cart.adjustments:
        # Stock changed since items were added: let the customer review before paying.
        for note in cart.adjustments:
            messages.warning(request, note)
        return redirect("cart:detail")
    if not lines:
        messages.info(request, "Your cart is empty.")
        return redirect("cart:detail")
    subtotal = Cart.subtotal_of(lines)
    user = request.user
    if cart.coupon_code and request.method == "GET":
        # When placing the order, a code that stopped working stops the order instead (see place_order),
        # so nobody is charged more than the total they were shown.
        check = totals(subtotal, None, cart.coupon_code, user)
        if check.coupon_problem:
            # Tell them now, rather than failing when they press "Place order".
            messages.warning(request, f"{check.coupon_problem} The code was removed.")
            cart.coupon_code = ""

    last = user.orders.first()
    initial = {"full_name": user.get_full_name(), "email": user.email, "phone": user.phone}
    if last:
        initial.update(address=last.address, city=last.city, region=last.region, phone=last.phone or user.phone)
        if last.pickup_station_id:  # they collected last time: offer the same station
            initial.update(delivery_method="station", pickup_station=last.pickup_station_id, address="", city="")

    form = CheckoutForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        details = {k: v for k, v in form.cleaned_data.items() if k not in ("payment_method", "delivery_method")}
        try:
            order = place_order(
                user=user, cart=cart, details=details, payment_method=form.cleaned_data["payment_method"],
                expected_subtotal=_shown_subtotal(request), coupon_code=cart.coupon_code,
            )
        except CheckoutError as exc:
            messages.error(request, str(exc))
            return redirect("cart:detail")
        cart.clear()
        notifications.order_placed(order)
        if order.payment_method == Order.PaymentMethod.ONLINE:
            return redirect("payments:pay_order", number=order.number)
        messages.success(request, "Thank you! Your order has been placed. Pay with cash when it arrives.")
        return redirect(order)

    region = form["region"].value() or None
    station = form.station
    weight = Cart.weight_of(lines)
    t = totals(subtotal, region, cart.coupon_code, user, weight, station)
    return render(request, "orders/checkout.html", {
        "form": form, "lines": lines, "subtotal": subtotal, "shipping": t.shipping, "total": t.total, "totals": t,
        "region_known": bool(region or station),
        # For the script that updates the delivery fee and total when the region changes.
        "pricing": {
            "subtotal": str(subtotal), "weight": str(weight), "symbol": settings.CURRENCY_SYMBOL,
            **DeliveryRate.script_rates(),
            "stations": {str(h.pk): {"region": h.region, "discount": str(h.pickup_discount), "name": h.name,
                                     "where": h.collect_line}
                         for h in (form.fields["pickup_station"].queryset if "pickup_station" in form.fields else [])},
            "coupon": None if not t.coupon else {
                "free_delivery": t.coupon.kind == t.coupon.Kind.FREE_DELIVERY,
                "items_discount": str(t.coupon.discount_for(subtotal, 0)),
            },
        },
    })


@login_required
def order_list(request):
    orders = request.user.orders.prefetch_related("items")
    return render(request, "orders/list.html", {"orders": orders})


@login_required
def order_detail(request, number):
    order = get_object_or_404(Order.objects.prefetch_related("items__store"), number=number, user=request.user)
    return render(request, "orders/detail.html", {"order": order})


@login_required
@require_POST
def order_cancel(request, number):
    order = get_object_or_404(Order, number=number, user=request.user)
    if order.can_cancel:
        order.cancel()
        notifications.order_cancelled(order, by_customer=True)
        messages.success(request, f"Order {order.number} was cancelled.")
    else:
        messages.error(request, "This order can no longer be cancelled. Please contact us.")
    return redirect(order)


MAX_SHEETS = 100  # per print run


def can_print_sheets(user):
    """Staff who handle orders or parcels. Customers and vendors never see these sheets."""
    return user.is_authenticated and user.is_staff and (
        user.has_perm("orders.view_order") or user.has_perm("parcels.dispatch_parcel")
    )


@login_required
def delivery_sheets(request):
    """Full-page delivery sheets for staff to print and send with the orders: ?n=<order number>&n=..."""
    if not can_print_sheets(request.user):
        raise PermissionDenied
    from parcels import codes

    numbers = [n.strip().upper() for n in request.GET.getlist("n") if n.strip()][:MAX_SHEETS]
    orders = list(
        Order.objects.filter(number__in=numbers).prefetch_related(
            Prefetch("items", queryset=OrderItem.objects.select_related("store").order_by("store__name", "pk")),
            "parcels",
        )
    )
    if not orders:
        raise Http404("No orders to print.")
    position = {n: i for i, n in enumerate(numbers)}
    orders.sort(key=lambda o: position.get(o.number, 0))
    for o in orders:
        admin_url = request.build_absolute_uri(reverse("admin:orders_order_change", args=[o.pk]))
        o.sheet_qr = codes.qr_svg(admin_url)
        o.sheet_barcode = codes.barcode_svg(o.number)
        o.cash_to_collect = (o.total if o.payment_method == Order.PaymentMethod.COD and not o.is_paid
                             and o.status != Order.Status.CANCELLED else 0)
        o.item_count = sum(i.quantity for i in o.items.all())
    return render(request, "orders/delivery_sheets.html", {"orders": orders, "printed_by": request.user})

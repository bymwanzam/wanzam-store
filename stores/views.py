import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.db.models.functions import TruncDate
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from catalog.forms import order_variants
from core.templatetags.shop import money
from catalog.models import Brand, Product, ProductImage
from orders import notifications
from orders.models import Order, OrderItem

from . import payouts, pos as pos_service
from .forms import MAX_GALLERY, PayoutDetailsForm, ProductForm, StoreForm, VariantFormSet
from .models import Payout, PosSale, Store


def vendor_required(view):
    """Logged in, owns a store, and the store is approved. Passes `store` to the view."""

    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        store = request.user.store_or_none
        if store is None:
            return redirect("stores:apply")
        if not store.is_approved:
            return redirect("stores:pending")
        return view(request, store, *args, **kwargs)

    return wrapper


@login_required
def apply(request):
    if request.user.store_or_none:
        return redirect("stores:dashboard")
    form = StoreForm(request.POST or None, request.FILES or None, initial={"email": request.user.email})
    if request.method == "POST" and form.is_valid():
        store = form.save(commit=False)
        store.owner = request.user
        store.save()
        messages.success(request, "Application received! We'll review your store shortly.")
        return redirect("stores:pending")
    return render(request, "stores/apply.html", {"form": form})


@login_required
def pending(request):
    store = request.user.store_or_none
    if store is None:
        return redirect("stores:apply")
    if store.is_approved:
        return redirect("stores:dashboard")
    return render(request, "stores/pending.html", {"store": store})


def _store_items(store):
    return OrderItem.objects.filter(store=store).select_related("order")


@vendor_required
def dashboard(request, store):
    items = _store_items(store)
    live = items.exclude(status=OrderItem.Status.CANCELLED)
    stats = live.aggregate(gross=Sum("line_total"), commission=Sum("commission"))
    delivered = live.filter(status=OrderItem.Status.DELIVERED).aggregate(gross=Sum("line_total"), c=Sum("commission"))
    products = store.products.all()
    context = {
        "store": store,
        "gross": stats["gross"] or 0,
        "net": (stats["gross"] or 0) - (stats["commission"] or 0),
        "earned": (delivered["gross"] or 0) - (delivered["c"] or 0),
        "to_fulfil": items.filter(status__in=[OrderItem.Status.PENDING, OrderItem.Status.PROCESSING]).count(),
        "product_count": products.count(),
        "low_stock": products.filter(stock__lte=5, is_active=True).order_by("stock")[:5],
        "recent_items": items.order_by("-order__created_at")[:8],
        "pending_count": items.filter(status=OrderItem.Status.PENDING).count(),
        "processing_count": items.filter(status=OrderItem.Status.PROCESSING).count(),
        "out_of_stock": products.filter(stock=0, is_active=True).count(),
        "available": payouts.balances(store)["available"],
        "pos_today": pos_service.summary(_sales_on(store, timezone.localdate())),
    }
    context.update(_sales_chart(live))
    return render(request, "stores/dashboard.html", context)


CHART_DAYS = 14


def _sales_chart(live_items):
    """Daily sales for the last two weeks. Unpaid online orders don't count: the vendor hasn't been told yet."""
    counted = live_items.exclude(
        order__payment_method=Order.PaymentMethod.ONLINE, order__payment_status=Order.PaymentStatus.UNPAID
    ).exclude(order__status=Order.Status.CANCELLED)
    today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    start = today - timedelta(days=CHART_DAYS - 1)
    rows = {
        r["day"]: r for r in counted.filter(order__created_at__gte=start)
        .annotate(day=TruncDate("order__created_at")).values("day")
        .annotate(total=Sum("line_total"), n=Count("order", distinct=True))
    }
    days = []
    for i in range(CHART_DAYS):
        day = (start + timedelta(days=i)).date()
        row = rows.get(day, {})
        days.append({"date": day, "total": row.get("total") or Decimal(0), "orders": row.get("n", 0)})
    peak = max(d["total"] for d in days) or 1
    for d in days:
        d["height"] = max(int(d["total"] / peak * 100), 2 if d["total"] else 0)
    return {
        "chart": days,
        "chart_total": sum(d["total"] for d in days),
        "today_sales": days[-1]["total"],
        "today_orders": days[-1]["orders"],
    }


@vendor_required
def product_list(request, store):
    q = request.GET.get("q", "").strip()
    products = store.products.select_related("category")
    if q:
        products = products.filter(
            Q(name__icontains=q) | Q(category__name__icontains=q) | Q(barcode=q) | Q(variants__barcode=q)
        ).distinct()
    page = Paginator(products, 20).get_page(request.GET.get("page"))
    return render(request, "stores/product_list.html", {"store": store, "page": page, "q": q})


def _product_form(request, store, product=None):
    """Add or edit a product with its options and extra photos (one page, one save)."""
    editing = product is not None
    instance = product or Product(store=store)
    form = ProductForm(request.POST or None, request.FILES or None, instance=instance)
    # A post without the options table (e.g. from an older page) leaves the options as they are.
    with_options = request.method != "POST" or "opt-TOTAL_FORMS" in request.POST
    variants = VariantFormSet(request.POST if request.method == "POST" and with_options else None,
                              instance=instance, prefix="opt")
    if request.method == "POST" and form.is_valid() and (not with_options or variants.is_valid()):
        with transaction.atomic():
            saved = form.save(commit=False)
            saved.store = store
            saved.save()
            if with_options:
                variants.instance = saved
                variants.save()
            order_variants(saved)  # S, M, L... whatever order they were typed in
            for photo_id in request.POST.getlist("remove_photo"):
                ProductImage.objects.filter(pk=photo_id, product=saved).delete()
            start = (saved.gallery.aggregate(m=Max("sort_order"))["m"] or 0) + 1
            for n, photo in enumerate(form.cleaned_data["new_photos"]):
                ProductImage.objects.create(product=saved, image=photo, sort_order=start + n)
            saved.sync_stock()
        messages.success(request, f"{saved.name} was {'updated' if editing else 'added'}.")
        return redirect("stores:product_list")
    return render(request, "stores/product_form.html", {
        "store": store, "form": form, "variants": variants, "product": product, "creating": not editing,
        "gallery": product.gallery.all() if editing else [], "max_gallery": MAX_GALLERY,
        "brands": Brand.objects.values_list("name", flat=True),
    })


@vendor_required
def product_create(request, store):
    return _product_form(request, store)


@vendor_required
def product_edit(request, store, pk):
    return _product_form(request, store, get_object_or_404(Product, pk=pk, store=store))


@vendor_required
def product_delete(request, store, pk):
    product = get_object_or_404(Product, pk=pk, store=store)
    if request.method == "POST":
        if product.order_items.exists():
            # Keep it for order history; just stop selling it.
            product.is_active = False
            product.save(update_fields=["is_active", "updated_at"])
            messages.info(request, f"{product.name} has past orders, so it was unlisted instead of deleted.")
        else:
            product.delete()
            messages.success(request, f"{product.name} was deleted.")
        return redirect("stores:product_list")
    return render(request, "stores/product_confirm_delete.html", {"store": store, "product": product})


@vendor_required
def order_list(request, store):
    status = request.GET.get("status", "")
    mine = OrderItem.objects.filter(store=store)
    if status:
        mine = mine.filter(status=status)
    orders = (
        Order.objects.filter(pk__in=mine.values("order_id"))
        .annotate(
            my_items=Count("items", filter=Q(items__store=store)),
            my_total=Sum("items__line_total", filter=Q(items__store=store)),
        )
        .order_by("-created_at")
    )
    page = Paginator(orders, 20).get_page(request.GET.get("page"))
    return render(request, "stores/order_list.html", {
        "store": store, "page": page, "status": status, "statuses": OrderItem.Status.choices,
    })


@vendor_required
def order_detail(request, store, number):
    order = get_object_or_404(
        Order.objects.filter(pk__in=OrderItem.objects.filter(store=store).values("order_id")), number=number
    )
    items = order.items.filter(store=store)
    parcels = order.parcels.filter(store=store)
    in_parcel = parcels.exclude(status__in=["cancelled", "returned"]).values("order_items")
    can_ship = order.status != Order.Status.CANCELLED and items.filter(
        status=OrderItem.Status.PROCESSING
    ).exclude(pk__in=in_parcel.filter(order_items__isnull=False)).exists()
    return render(request, "stores/order_detail.html", {
        "store": store, "order": order, "items": items, "parcels": parcels, "can_ship": can_ship,
    })


@vendor_required
@require_POST
def item_status(request, store, pk):
    item = get_object_or_404(OrderItem.objects.select_related("order"), pk=pk, store=store)
    new_status = request.POST.get("status")
    if item.order.status == Order.Status.CANCELLED:
        messages.error(request, "This order was cancelled.")
    else:
        try:
            item.set_status(new_status)
            notifications.item_status_changed(item)
            messages.success(request, f"{item.product_name}: {item.get_status_display()}.")
        except ValueError as exc:
            messages.error(request, str(exc))
    return redirect("stores:order_detail", number=item.order.number)


@vendor_required
def settings_view(request, store):
    which = request.POST.get("section") if request.method == "POST" else None
    form = StoreForm(request.POST if which == "store" else None, request.FILES if which == "store" else None,
                     instance=store)
    payout_form = PayoutDetailsForm(request.POST if which == "payout" else None, instance=store, prefix="payout")
    if which == "store" and form.is_valid():
        form.save()
        messages.success(request, "Store details saved.")
        return redirect("stores:settings")
    if which == "payout" and payout_form.is_valid():
        payout_form.save()
        messages.success(request, "Payout details saved.")
        return redirect("stores:payouts")
    return render(request, "stores/settings.html", {"store": store, "form": form, "payout_form": payout_form})


@vendor_required
def payout_list(request, store):
    page = Paginator(store.payouts.all(), 20).get_page(request.GET.get("page"))
    return render(request, "stores/payouts.html", {
        "store": store, "page": page, "b": payouts.balances(store),
    })


@vendor_required
def payout_detail(request, store, pk):
    payout = get_object_or_404(Payout, pk=pk, store=store)
    items = payout.items.select_related("order").order_by("order__created_at")
    return render(request, "stores/payout_detail.html", {"store": store, "payout": payout, "items": items})


# ---- Point of sale (walk-in customers at the vendor's own shop) ----------------------------

def _pos_products(store):
    """What the vendor sells at their shop (listed, and set to in store or both), as plain data for the register."""
    products = store.products.for_pos().prefetch_related("variants").select_related("category").order_by("name")
    out = []
    for p in products:
        variants = [{"id": v.pk, "name": v.name, "price": str(v.unit_price), "stock": v.stock, "barcode": v.barcode}
                    for v in p.variants.all() if v.is_active]
        if p.has_variants and not variants:
            continue  # every option is switched off: nothing to sell
        out.append({
            "id": p.pk, "name": p.name, "category": p.category.name, "price": str(p.price), "stock": p.stock,
            "image": p.image.url if p.image else "", "variants": variants, "barcode": p.barcode,
        })
    return out


@vendor_required
def pos(request, store):
    start_lines = []
    if request.method == "POST":
        try:
            raw = json.loads(request.POST.get("lines") or "[]")
            # Put the cart back on the page if the sale is refused, so nothing has to be rung up again.
            start_lines = [{"product": int(x["product"]), "variant": int(x["variant"]) if x.get("variant") else None,
                            "qty": int(x["qty"])} for x in raw][:pos_service.MAX_LINES]
        except (TypeError, ValueError, KeyError, AttributeError):
            raw = None
        try:
            sale = pos_service.record_sale(
                store, raw, payment_method=request.POST.get("payment_method", ""),
                discount=request.POST.get("discount") or 0, tendered=request.POST.get("tendered") or None,
                reference=request.POST.get("reference", ""), note=request.POST.get("note", ""), by=request.user,
            )
        except pos_service.SaleError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"Sale {sale.number} recorded: {money(sale.total)} {sale.get_payment_method_display()}.")
            return redirect(f"{sale.get_absolute_url()}?new=1")
    return render(request, "stores/pos.html", {
        "store": store, "products": _pos_products(store), "start_lines": start_lines,
        "methods": PosSale.PaymentMethod.choices, "posted": request.POST,
        "today": pos_service.summary(_sales_on(store, timezone.localdate())),
    })


def _sales_on(store, day):
    start = timezone.make_aware(datetime.combine(day, time.min))
    return store.pos_sales.filter(created_at__gte=start, created_at__lt=start + timedelta(days=1))


@vendor_required
def pos_sales(request, store):
    try:
        day = date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        day = timezone.localdate()
    sales = _sales_on(store, day)
    page = Paginator(sales.prefetch_related("items"), 30).get_page(request.GET.get("page"))
    return render(request, "stores/pos_sales.html", {
        "store": store, "page": page, "day": day, "s": pos_service.summary(sales),
        "prev_day": day - timedelta(days=1), "next_day": day + timedelta(days=1) if day < timezone.localdate() else None,
    })


@vendor_required
def pos_receipt(request, store, number):
    sale = get_object_or_404(PosSale.objects.prefetch_related("items"), store=store, number=number)
    return render(request, "stores/pos_receipt.html", {"store": store, "sale": sale, "new": "new" in request.GET})


@vendor_required
@require_POST
def pos_void(request, store, number):
    sale = get_object_or_404(PosSale, store=store, number=number)
    try:
        pos_service.void_sale(sale, by=request.user, reason=request.POST.get("reason", ""))
        messages.success(request, f"Sale {sale.number} was voided and its items are back in stock.")
    except pos_service.SaleError as exc:
        messages.error(request, str(exc))
    return redirect("stores:pos_receipt", number=sale.number)

from datetime import timedelta
from decimal import Decimal
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from catalog.models import Product
from orders import notifications
from orders.models import Order, OrderItem

from .forms import ProductForm, StoreForm
from .models import Store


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
        products = products.filter(Q(name__icontains=q) | Q(category__name__icontains=q))
    page = Paginator(products, 20).get_page(request.GET.get("page"))
    return render(request, "stores/product_list.html", {"store": store, "page": page, "q": q})


@vendor_required
def product_create(request, store):
    form = ProductForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        product = form.save(commit=False)
        product.store = store
        product.save()
        messages.success(request, f"{product.name} was added.")
        return redirect("stores:product_list")
    return render(request, "stores/product_form.html", {"store": store, "form": form, "creating": True})


@vendor_required
def product_edit(request, store, pk):
    product = get_object_or_404(Product, pk=pk, store=store)
    form = ProductForm(request.POST or None, request.FILES or None, instance=product)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"{product.name} was updated.")
        return redirect("stores:product_list")
    return render(request, "stores/product_form.html", {"store": store, "form": form, "product": product})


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
    form = StoreForm(request.POST or None, request.FILES or None, instance=store)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Store details saved.")
        return redirect("stores:settings")
    return render(request, "stores/settings.html", {"store": store, "form": form})

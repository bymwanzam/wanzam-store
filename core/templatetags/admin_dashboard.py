"""Figures for the admin home page. Each block is only worked out for staff allowed to see it."""
from datetime import timedelta
from decimal import Decimal

from django import template
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

register = template.Library()

CHART_DAYS = 14


def _counted_orders():
    """Orders that count as sales: not cancelled, and online ones only once paid."""
    from orders.models import Order

    return Order.objects.exclude(status=Order.Status.CANCELLED).exclude(
        payment_method=Order.PaymentMethod.ONLINE, payment_status=Order.PaymentStatus.UNPAID
    ).exclude(payment_status__in=[Order.PaymentStatus.FAILED, Order.PaymentStatus.REFUNDED])


def _sales(user, now):
    from orders.models import Order, OrderItem

    if not user.has_perm("orders.view_order"):
        return None
    today = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    month_ago = now - timedelta(days=30)
    orders = _counted_orders()
    last_30 = orders.filter(created_at__gte=month_ago)
    commission = OrderItem.objects.filter(order__in=last_30).exclude(
        status=OrderItem.Status.CANCELLED).aggregate(s=Sum("commission"))["s"]

    start = today - timedelta(days=CHART_DAYS - 1)
    per_day = {
        row["day"]: row for row in orders.filter(created_at__gte=start)
        .annotate(day=TruncDate("created_at")).values("day").annotate(total=Sum("total"), n=Count("id"))
    }
    days = []
    for i in range(CHART_DAYS):
        day = (start + timedelta(days=i)).date()
        row = per_day.get(day, {})
        days.append({"date": day, "total": row.get("total") or Decimal(0), "count": row.get("n", 0)})
    peak = max((d["total"] for d in days), default=0) or 1
    for d in days:
        d["height"] = max(int(d["total"] / peak * 100), 2 if d["total"] else 0)

    return {
        "today": orders.filter(created_at__gte=today).aggregate(s=Sum("total"))["s"] or 0,
        "today_count": orders.filter(created_at__gte=today).count(),
        "month": last_30.aggregate(s=Sum("total"))["s"] or 0,
        "month_count": last_30.count(),
        "commission": commission or 0,
        "to_fulfil": orders.filter(status__in=[Order.Status.PENDING, Order.Status.PROCESSING]).count(),
        "chart": days,
        "chart_total": sum(d["total"] for d in days),
        "recent": Order.objects.select_related("user")[:6],
    }


@register.simple_tag(takes_context=True)
def admin_dashboard(context):
    from catalog.models import FlashSale, Product
    from parcels.models import Parcel
    from payments.models import Payment
    from stores.models import Store

    user = context["request"].user
    now = timezone.now()
    data = {"sales": _sales(user, now), "now": now}
    if user.has_perm("stores.view_store"):
        data["stores_pending"] = Store.objects.filter(status=Store.Status.PENDING).count()
        data["stores_live"] = Store.objects.filter(status=Store.Status.APPROVED).count()
    if user.has_perm("parcels.view_parcel"):
        S = Parcel.Status
        parcels = Parcel.objects.aggregate(
            to_dispatch=Count("id", filter=Q(status=S.BOOKED)),
            on_road=Count("id", filter=Q(status__in=[S.PICKED_UP, S.IN_TRANSIT, S.OUT_FOR_DELIVERY])),
            problems=Count("id", filter=Q(status=S.FAILED_ATTEMPT)),
        )
        data["parcels"] = parcels
    if user.has_perm("catalog.view_product"):
        data["low_stock"] = Product.objects.filter(is_active=True, stock__lte=3).count()
        data["products"] = Product.objects.filter(is_active=True).count()
    if user.has_perm("catalog.view_flashsale"):
        data["flash_live"] = FlashSale.objects.live().count()
    if user.has_perm("chat.answer_chat"):
        from chat.models import Conversation
        data["chats_waiting"] = Conversation.objects.filter(staff_unread=True).count()
    if user.has_perm("payments.view_payment"):
        data["payments_waiting"] = Payment.objects.filter(status=Payment.Status.INITIALIZED).count()
    return data


@register.filter
def initials(text):
    parts = [p for p in str(text or "").split() if p]
    return "".join(p[0] for p in parts[:2]).upper() or "?"

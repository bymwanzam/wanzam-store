"""What each vendor is owed, and recording payouts.

An order item's earning (line total minus commission) becomes payable when all of these are true:
  - the item was delivered, at least PAYOUT_HOLD_DAYS ago (time for returns and complaints);
  - the order is paid (online payments are confirmed; cash orders once staff mark them paid,
    i.e. once the cash has reached the marketplace);
  - it isn't already in a payout.
A payout takes every payable item at that moment, so an item can never be paid twice.
"""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Count, DecimalField, ExpressionWrapper, F, Q, Sum
from django.utils import timezone

from orders.models import Order, OrderItem

from .models import Payout

ZERO = Decimal("0.00")
EARNING = ExpressionWrapper(F("line_total") - F("commission"), output_field=DecimalField(max_digits=12, decimal_places=2))


class PayoutError(Exception):
    pass


def _sum(qs):
    return qs.aggregate(s=Sum(EARNING))["s"] or ZERO


def hold_cutoff(now=None):
    return (now or timezone.now()) - timedelta(days=settings.PAYOUT_HOLD_DAYS)


def unpaid_delivered(store_ids=None):
    qs = OrderItem.objects.filter(status=OrderItem.Status.DELIVERED, payout__isnull=True)
    return qs if store_ids is None else qs.filter(store_id__in=store_ids)


def payable_items(store, now=None):
    return unpaid_delivered([store.pk]).filter(
        Q(delivered_at__isnull=True) | Q(delivered_at__lte=hold_cutoff(now)),  # no date: delivered before tracking
        order__payment_status=Order.PaymentStatus.PAID,
    )


def balances(store, now=None):
    """Money figures for the vendor's payouts page."""
    items = OrderItem.objects.filter(store=store)
    delivered = unpaid_delivered([store.pk])
    paid_orders = Q(order__payment_status=Order.PaymentStatus.PAID)
    in_hold = Q(delivered_at__gt=hold_cutoff(now))
    on_the_way = items.filter(status__in=[OrderItem.Status.PENDING, OrderItem.Status.PROCESSING,
                                          OrderItem.Status.SHIPPED]).exclude(
        order__payment_method=Order.PaymentMethod.ONLINE, order__payment_status=Order.PaymentStatus.UNPAID,
    )
    return {
        "on_the_way": _sum(on_the_way),
        "awaiting_payment": _sum(delivered.exclude(paid_orders)),
        "on_hold": _sum(delivered.filter(paid_orders).filter(in_hold)),
        "available": _sum(payable_items(store, now)),
        "paid_out": store.payouts.aggregate(s=Sum("amount"))["s"] or ZERO,
        "hold_days": settings.PAYOUT_HOLD_DAYS,
    }


def owed_by_store(now=None):
    """{store_id: (available, item_count)} for every store with money to pay out."""
    rows = (
        unpaid_delivered()
        .filter(Q(delivered_at__isnull=True) | Q(delivered_at__lte=hold_cutoff(now)),
                order__payment_status=Order.PaymentStatus.PAID, store__isnull=False)
        .values("store_id").annotate(total=Sum(EARNING), n=Count("pk"))
    )
    return {r["store_id"]: (r["total"], r["n"]) for r in rows if r["total"]}


@transaction.atomic
def record_payout(store, *, method, reference, note="", by=None, expected_amount=None, paid_at=None):
    """Record that `store` was paid everything currently payable. Returns the Payout.

    `expected_amount` is the amount the staff member saw; if more items became payable (or an
    order changed) in the meantime, nothing is recorded and they are asked to check again.
    """
    items = list(payable_items(store).select_for_update())
    amount = sum((i.line_total - i.commission for i in items), ZERO)
    if not items or amount <= 0:
        raise PayoutError(f"{store.name} has nothing to pay out right now.")
    if expected_amount is not None and amount != Decimal(expected_amount):
        raise PayoutError(
            f"The amount owed to {store.name} changed to {amount} while you were on this page. Check it and try again."
        )
    if not (reference or "").strip():
        raise PayoutError("Enter the Mobile Money transaction ID or bank reference.")
    payout = Payout.objects.create(
        store=store, amount=amount, method=method, paid_to=store.payout_details, reference=reference.strip(),
        note=note.strip(), recorded_by=by, paid_at=paid_at or timezone.now(),
    )
    OrderItem.objects.filter(pk__in=[i.pk for i in items]).update(payout=payout)

    from . import notifications

    notifications.payout_recorded(payout)
    return payout

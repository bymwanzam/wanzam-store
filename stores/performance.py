"""How a seller is doing, for the product page: worked out from their orders and reviews.

Figures appear only once there is enough to go on, so one bad order can't brand a new seller.
"""
from django.db.models import Avg, Count, Q

MIN_ORDERS = 5    # finished items (delivered or cancelled by the seller) before order figures show
MIN_REVIEWS = 3   # reviews before the rating shows
RECENT = 100      # delivery speed is the average over this many latest deliveries


def _grade(value, bands):
    """bands: [(test, label, tone)], checked in order; the first whose test passes wins."""
    for test, label, tone in bands:
        if test(value):
            return label, tone
    return bands[-1][1], bands[-1][2]


def seller_performance(store):
    from catalog.models import Review
    from orders.models import OrderItem

    S = OrderItem.Status
    items = OrderItem.objects.filter(store=store)
    c = items.aggregate(
        delivered=Count("pk", filter=Q(status=S.DELIVERED)),
        cancelled=Count("pk", filter=Q(status=S.CANCELLED, seller_cancelled=True)),
    )
    finished = c["delivered"] + c["cancelled"]
    r = Review.objects.filter(product__store=store).aggregate(avg=Avg("rating"), n=Count("pk"))

    rows = []
    score = None
    if finished >= MIN_ORDERS:
        score = round(100 * c["delivered"] / finished)

        times = items.filter(status=S.DELIVERED, delivered_at__isnull=False).order_by("-delivered_at")
        times = list(times.values_list("order__created_at", "delivered_at")[:RECENT])
        if times:
            days = sum((done - placed).total_seconds() for placed, done in times) / len(times) / 86400
            label, tone = _grade(days, [
                (lambda d: d <= 2, "Excellent", "good"), (lambda d: d <= 4, "Good", "good"),
                (lambda d: d <= 7, "Average", "ok"), (lambda d: True, "Slow", "bad"),
            ])
            rows.append(("Delivery speed", label, tone, f"Orders arrive in about {max(round(days), 1)} day(s) on average."))

        rate = 100 * c["cancelled"] / finished
        label, tone = _grade(rate, [
            (lambda p: p <= 2, "Excellent", "good"), (lambda p: p <= 5, "Good", "good"),
            (lambda p: p <= 10, "Average", "ok"), (lambda p: True, "Poor", "bad"),
        ])
        rows.append(("Cancellation rate", label, tone, f"The seller cancelled {round(rate)}% of their orders."))

    if r["n"] >= MIN_REVIEWS:
        label, tone = _grade(r["avg"], [
            (lambda a: a >= 4.5, "Excellent", "good"), (lambda a: a >= 4, "Good", "good"),
            (lambda a: a >= 3, "Average", "ok"), (lambda a: True, "Poor", "bad"),
        ])
        rows.append(("Customer rating", label, tone, f"{r['avg']:.1f} out of 5 from {r['n']} reviews."))

    return {"score": score, "orders": finished, "rows": rows}

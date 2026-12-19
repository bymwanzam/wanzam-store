"""Order totals: items, delivery by region and coupon discount.

The cart page, the checkout page and place_order all use totals(), so the customer is always
shown exactly what they will be charged.
"""
from dataclasses import dataclass
from decimal import Decimal

from .models import Coupon, CouponError, DeliveryRate


@dataclass
class Totals:
    subtotal: Decimal
    shipping: Decimal
    discount: Decimal = Decimal("0.00")
    coupon: Coupon | None = None
    coupon_code: str = ""
    coupon_problem: str = ""  # why the code typed can't be used (empty when it applies or none was typed)
    coupon_problem_reason: str = ""
    region: str | None = None
    weight_kg: Decimal = Decimal("0")

    @property
    def total(self):
        return self.subtotal + self.shipping - self.discount


def find_coupon(code, subtotal, user=None, lock=False):
    """The usable coupon for `code`, or raise CouponError saying why not."""
    qs = Coupon.objects.select_for_update() if lock else Coupon.objects
    coupon = qs.filter(code=Coupon.clean_code(code)).first()
    if coupon is None:
        raise CouponError(f"The code {Coupon.clean_code(code)} isn't valid.")
    coupon.check_usable(subtotal, user)
    return coupon


def totals(subtotal, region=None, coupon_code="", user=None, weight_kg=0, station=None):
    """`weight_kg` is the whole order's weight: delivery costs more for heavier orders.
    `station`: the pickup station chosen instead of home delivery (cheaper by its discount)."""
    if station is not None:
        region = station.region
    shipping = DeliveryRate.shipping_for(subtotal, region, weight_kg, station)
    t = Totals(subtotal=subtotal, shipping=shipping, region=region or None, weight_kg=Decimal(weight_kg or 0),
               coupon_code=Coupon.clean_code(coupon_code))
    if t.coupon_code and subtotal > 0:
        try:
            t.coupon = find_coupon(t.coupon_code, subtotal, user)
        except CouponError as exc:
            t.coupon_problem, t.coupon_problem_reason = str(exc), exc.reason
        else:
            t.discount = t.coupon.discount_for(subtotal, shipping)
    return t

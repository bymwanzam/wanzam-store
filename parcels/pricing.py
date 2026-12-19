"""Parcel prices. The same function prices the quote form, the live booking summary and the booking itself."""
import math
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings

from .models import Parcel, Rate, Route

CENT = Decimal("0.01")


def _money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _same(a, b):
    return (a or "").strip().casefold() == (b or "").strip().casefold()


def route_for(pickup_city, pickup_region, delivery_city, delivery_region):
    if not _same(pickup_region, delivery_region):
        return Route.OTHER_REGION
    if _same(pickup_city, delivery_city):
        return Route.SAME_CITY
    return Route.SAME_REGION


@dataclass
class Quote:
    route: str
    route_label: str
    eta: str
    charged_weight_kg: Decimal
    delivery_fee: Decimal
    pickup_fee: Decimal
    insurance_fee: Decimal

    @property
    def total(self):
        return self.delivery_fee + self.pickup_fee + self.insurance_fee

    def as_dict(self):
        return {
            "route": self.route, "route_label": self.route_label, "eta": self.eta,
            "charged_weight_kg": str(self.charged_weight_kg), "delivery_fee": str(self.delivery_fee),
            "pickup_fee": str(self.pickup_fee), "insurance_fee": str(self.insurance_fee), "total": str(self.total),
        }


class NoRate(Exception):
    """No price set for this route yet (add it under Parcel services > Rates in the admin)."""


def insurance_fee(declared_value):
    value = Decimal(declared_value or 0)
    if value <= 0:
        return Decimal("0.00")
    fee = value * Decimal(settings.PARCEL_INSURANCE_PERCENT) / 100
    return _money(max(fee, Decimal(settings.PARCEL_INSURANCE_MIN_FEE)))


def quote(*, pickup_city, pickup_region, delivery_city, delivery_region, size, weight_kg,
          pickup_method=Parcel.PickupMethod.PICKUP, insured=False, declared_value=0, delivery_hub=None):
    """`delivery_hub`: the pickup station the receiver collects from (its discount comes off the delivery fee)."""
    if delivery_hub is not None:
        delivery_city, delivery_region = delivery_hub.city, delivery_hub.region
    route = route_for(pickup_city, pickup_region, delivery_city, delivery_region)
    rate = Rate.objects.filter(route=route).first()
    if rate is None:
        raise NoRate(route)
    charged = max(Decimal(weight_kg), Decimal(str(Parcel.SIZE_MIN_KG.get(size, 0))))
    extra_kg = max(Decimal(0), charged - rate.included_kg)
    delivery = rate.base_fee + rate.per_extra_kg * math.ceil(extra_kg)  # each started kg counts
    if delivery_hub is not None:
        delivery = max(delivery - delivery_hub.pickup_discount, Decimal(0))
    return Quote(
        route=route,
        route_label=Route(route).label,
        eta=rate.eta,
        charged_weight_kg=_money(charged),
        delivery_fee=_money(delivery),
        pickup_fee=_money(settings.PARCEL_PICKUP_FEE if pickup_method == Parcel.PickupMethod.PICKUP else 0),
        insurance_fee=insurance_fee(declared_value) if insured else Decimal("0.00"),
    )


def quote_from(data):
    """Quote from a validated QuoteForm's cleaned_data."""
    return quote(
        pickup_city=data["pickup_city"], pickup_region=data["pickup_region"],
        delivery_city=data["delivery_city"], delivery_region=data["delivery_region"],
        size=data["size"], weight_kg=data["weight_kg"], pickup_method=data["pickup_method"],
        insured=data.get("insured") or False, declared_value=data.get("declared_value") or 0,
        delivery_hub=data.get("delivery_hub") if data.get("delivery_method") == Parcel.DeliveryMethod.STATION else None,
    )

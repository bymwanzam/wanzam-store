"""Everything that changes a parcel goes through here, so the rules, history and messages stay consistent."""
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from orders import notifications as order_notifications
from orders.models import Order, OrderItem

from . import notifications
from .models import Parcel, ParcelEvent
from .pricing import quote

S = Parcel.Status

PUBLIC_NOTES = {
    S.AWAITING_PAYMENT: "Booking received. Waiting for payment.",
    S.BOOKED: "Booked. Waiting to be collected.",
    S.PICKED_UP: "Collected from the sender.",
    S.IN_TRANSIT: "On the way to the destination city.",
    S.OUT_FOR_DELIVERY: "With the rider for delivery.",
    S.AT_STATION: "Ready for collection at the pickup station.",
    S.DELIVERED: "Delivered.",
    S.FAILED_ATTEMPT: "We couldn't deliver it this time. We'll try again.",
    S.RETURNED: "Returned to the sender.",
    S.CANCELLED: "Booking cancelled.",
}


def _event(parcel, status, *, by=None, note="", location="", public=True, latitude=None, longitude=None,
           rider=None, station_delivery=False):
    # A rider earns for the pickups and deliveries they record themselves, at their rate today.
    # `station_delivery`: the officer confirmed receiving the rider's parcel at the station, which is the
    # rider's delivery (riders can't record it themselves).
    pay = Decimal("0")
    if station_delivery and rider is not None:
        pay = rider.pay_per_delivery
    elif rider is not None and by is not None and rider.user_id == by.pk:
        pay = {S.PICKED_UP: rider.pay_per_pickup, S.DELIVERED: rider.pay_per_delivery}.get(status, Decimal("0"))
    return ParcelEvent.objects.create(
        parcel=parcel, status=status, note=note or (PUBLIC_NOTES.get(status, "") if public else ""),
        location=location, is_public=public, created_by=by, latitude=latitude, longitude=longitude,
        rider=rider if pay else None, rider_pay=pay,
    )


def order_cash_for(order, items, exclude=None):
    """Cash the rider should collect for an unpaid cash-on-delivery shop order, for the parcel carrying `items`.

    The items' price, plus the order's delivery fee less any coupon on the first parcel of the order,
    and never more than the customer still owes (cancelled items and other parcels' cash taken off).
    """
    if order is None or order.payment_method != Order.PaymentMethod.COD or order.is_paid:
        return Decimal("0.00")
    others = order.parcels.exclude(status__in=[S.CANCELLED, S.RETURNED])
    if exclude is not None:
        others = others.exclude(pk=exclude.pk)
    cancelled = order.items.filter(status=OrderItem.Status.CANCELLED).aggregate(s=Sum("line_total"))["s"] or 0
    already = others.aggregate(s=Sum("order_cash"))["s"] or 0
    fees = 0 if others.exists() else order.shipping - order.discount
    here = sum((i.line_total for i in items if i.status != OrderItem.Status.CANCELLED), Decimal("0.00")) + fees
    left = order.total - cancelled - already
    return max(Decimal("0.00"), min(here, left))


def price(parcel):
    """(Re)price a parcel from its own details. Never trusts prices sent by the browser."""
    q = quote(
        pickup_city=parcel.pickup_city, pickup_region=parcel.pickup_region,
        delivery_city=parcel.delivery_city, delivery_region=parcel.delivery_region,
        size=parcel.size, weight_kg=parcel.weight_kg, pickup_method=parcel.pickup_method,
        insured=parcel.insured, declared_value=parcel.declared_value,
        delivery_hub=parcel.delivery_hub if parcel.to_station else None,
    )
    parcel.route = q.route
    parcel.charged_weight_kg = q.charged_weight_kg
    parcel.delivery_fee = q.delivery_fee
    parcel.pickup_fee = q.pickup_fee
    parcel.insurance_fee = q.insurance_fee
    parcel.total = q.total
    return q


class BookingError(ValueError):
    pass


def business_for(user):
    """The approved business account this person books on, if any."""
    if not user.is_authenticated:
        return None
    return user.business_accounts.filter(status="approved").first()


@transaction.atomic
def book(parcel, *, by, order_items=()):
    """Save a new parcel (built from the booking form) and tell the people involved."""
    price(parcel)
    parcel.sender = by
    if parcel.payment_method == Parcel.PaymentMethod.INVOICE:
        account = business_for(by)
        if account is None:
            raise BookingError("Your business account isn't approved, so this can't be billed to it.")
        account = type(account).objects.select_for_update().get(pk=account.pk)  # one booking at a time per account
        if account.credit_limit is not None and account.owed() + parcel.total > account.credit_limit:
            raise BookingError(
                f"This would take {account.name} over its credit limit of {account.credit_limit}. "
                "Please pay your open invoices or choose another way to pay."
            )
        parcel.business = account
    if parcel.pickup_method == Parcel.PickupMethod.DROPOFF and parcel.dropoff_hub:
        parcel.pickup_address = parcel.dropoff_hub.address
    if parcel.payment_method == Parcel.PaymentMethod.MARKETPLACE:
        parcel.payment_status = Parcel.PaymentStatus.COVERED
        parcel.order_cash = order_cash_for(parcel.order, order_items)
    if parcel.payment_method == Parcel.PaymentMethod.ONLINE:
        parcel.status = S.AWAITING_PAYMENT
    else:
        parcel.status = S.BOOKED
    while Parcel.objects.filter(tracking_number=parcel.tracking_number).exists():  # astronomically rare
        parcel.tracking_number = Parcel._meta.get_field("tracking_number").default()
    parcel.save()
    if order_items:
        parcel.order_items.set(order_items)
    _event(parcel, parcel.status, by=by, location=parcel.pickup_city)
    if parcel.status == S.BOOKED:
        notifications.booked(parcel)
    return parcel


@transaction.atomic
def mark_paid(parcel):
    """Online payment confirmed. Returns False if it was already recorded (callback + webhook)."""
    parcel = Parcel.objects.select_for_update().get(pk=parcel.pk)
    if parcel.payment_status == Parcel.PaymentStatus.PAID:
        return False
    parcel.payment_status = Parcel.PaymentStatus.PAID
    parcel.paid_at = timezone.now()
    fields = ["payment_status", "paid_at", "updated_at"]
    if parcel.status == S.AWAITING_PAYMENT:
        parcel.status = S.BOOKED
        fields.append("status")
    parcel.save(update_fields=fields)
    if parcel.status == S.BOOKED:
        _event(parcel, S.BOOKED, note="Payment received. Waiting to be collected.", location=parcel.pickup_city)
        notifications.booked(parcel)
    return True


@transaction.atomic
def assign(parcel, rider, *, by):
    parcel.rider = rider
    parcel.save(update_fields=["rider", "updated_at"])
    _event(parcel, parcel.status, by=by, public=False,
           note=f"Assigned to rider {rider.user}" if rider else "Rider unassigned")


@transaction.atomic
def advance(parcel, new_status, *, by, note="", location="", received_by="", proof_photo=None, rider=None,
            latitude=None, longitude=None, officer=None):
    """Move a parcel to its next step. Raises ValueError if the step isn't allowed.

    `officer`: the station officer making the change (receiving it at, or handing it over from, their station).
    Any cash they take is then held by them rather than a rider.
    """
    parcel = Parcel.objects.select_for_update().get(pk=parcel.pk)
    if new_status not in parcel.allowed_next():
        raise ValueError(
            f"A parcel that is {parcel.get_status_display().lower()} can't be marked "
            f"{Parcel.Status(new_status).label.lower()}." if new_status in S.values else "Unknown status."
        )
    if new_status == S.BOOKED:
        raise ValueError("A parcel is booked once its payment is confirmed.")
    if new_status == S.AT_STATION and not parcel.to_station:
        raise ValueError("This parcel is going to an address, not a pickup station.")
    if officer is not None and parcel.delivery_hub_id != officer.hub_id:
        raise ValueError("This parcel is for another pickup station.")
    # Station parcels: the station officer confirms receiving it, and only then hands it to the customer.
    if new_status == S.AT_STATION and officer is None:
        raise ValueError("Only the pickup station's officer can confirm receiving a parcel there.")
    if parcel.to_station and new_status == S.DELIVERED and (officer is None or parcel.status != S.AT_STATION):
        raise ValueError("The station officer must confirm receiving this parcel before handing it to the customer.")
    rider_dropped = (new_status == S.AT_STATION and parcel.rider_id is not None
                     and parcel.status in (S.PICKED_UP, S.IN_TRANSIT, S.OUT_FOR_DELIVERY))
    if new_status == S.DELIVERED and not received_by.strip():
        raise ValueError("Enter the name of the person who received the parcel.")
    if new_status == S.FAILED_ATTEMPT and not note.strip():
        raise ValueError("Say why the delivery failed (e.g. receiver not answering).")

    fields = ["status", "updated_at"]
    cash = parcel.cash_to_collect
    taken = Decimal("0")
    # A booked parcel dropped straight at its pickup station was collected from the sender there.
    from_sender = new_status == S.PICKED_UP or (new_status == S.AT_STATION and parcel.status == S.BOOKED)
    if (cash == "pickup" and from_sender) or (cash == "delivery" and new_status == S.DELIVERED):
        parcel.payment_status = Parcel.PaymentStatus.PAID
        parcel.paid_at = timezone.now()
        taken += parcel.total
        fields += ["payment_status", "paid_at"]
    if new_status == S.DELIVERED and parcel.order_cash:
        taken += parcel.order_cash  # the shop order's cash, from the receiver
    if taken:
        parcel.cash_collected += taken
        if officer is not None:
            parcel.cash_officer, parcel.cash_collected_by = officer, None
        else:
            parcel.cash_collected_by = rider or parcel.rider
        fields += ["cash_collected", "cash_collected_by", "cash_officer"]
    parcel.status = new_status
    if new_status == S.DELIVERED:
        parcel.received_by = received_by.strip()
        parcel.delivered_at = timezone.now()
        fields += ["received_by", "delivered_at"]
        if proof_photo:
            parcel.proof_photo = proof_photo
            fields.append("proof_photo")
    parcel.save(update_fields=fields)

    public_note = note.strip()
    if new_status == S.DELIVERED:
        public_note = (f"Collected at {parcel.delivery_hub.name} by {parcel.received_by}." if parcel.to_station
                       else f"Delivered. Received by {parcel.received_by}.")
    elif new_status == S.AT_STATION:
        public_note = f"Ready for collection at {parcel.delivery_hub.name}, {parcel.delivery_hub.city}."
        location = location or parcel.delivery_hub.city
    if latitude is None or longitude is None:
        latitude = longitude = None  # a position needs both
    event = _event(parcel, new_status, by=by, note=public_note, location=location.strip(),
                   latitude=latitude, longitude=longitude, rider=parcel.rider if rider_dropped else rider,
                   station_delivery=rider_dropped)
    _sync_order_items(parcel, new_status)
    if new_status == S.DELIVERED and parcel.order_cash:
        _settle_order_cash(parcel.order)
    notifications.status_changed(parcel, event)
    return parcel


@transaction.atomic
def cancel(parcel, *, by, reason=""):
    parcel = Parcel.objects.select_for_update().get(pk=parcel.pk)
    if S.CANCELLED not in parcel.allowed_next():
        raise ValueError("This parcel can no longer be cancelled.")
    was_booked = parcel.status == S.BOOKED
    parcel.status = S.CANCELLED
    parcel.save(update_fields=["status", "updated_at"])
    event = _event(parcel, S.CANCELLED, by=by, note=reason or PUBLIC_NOTES[S.CANCELLED])
    if was_booked:  # nobody was told about a booking that was never paid for
        notifications.status_changed(parcel, event)
    return parcel


def _sync_order_items(parcel, new_status):
    """Keep the linked Wanzam order in step: collected (or at the station) = shipped, delivered = delivered."""
    if new_status not in (S.PICKED_UP, S.AT_STATION, S.DELIVERED):
        return
    I = OrderItem.Status
    for item in parcel.order_items.select_related("order", "store"):
        if item.status == I.CANCELLED or item.order.status == item.order.Status.CANCELLED:
            continue
        steps = [I.SHIPPED, I.DELIVERED] if new_status == S.DELIVERED else [I.SHIPPED]
        for step in steps:
            if step in item.allowed_next():
                item.set_status(step)
                order_notifications.item_status_changed(item)


def _settle_order_cash(order):
    """Mark a cash-on-delivery order paid once riders have collected everything the customer owes."""
    if order is None or order.is_paid:
        return
    collected = order.parcels.filter(status=S.DELIVERED).aggregate(s=Sum("order_cash"))["s"] or 0
    cancelled = order.items.filter(status=OrderItem.Status.CANCELLED).aggregate(s=Sum("line_total"))["s"] or 0
    if collected >= order.total - cancelled:
        order.mark_paid()

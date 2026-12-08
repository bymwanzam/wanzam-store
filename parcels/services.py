"""Everything that changes a parcel goes through here, so the rules, history and messages stay consistent."""
from django.db import transaction
from django.utils import timezone

from orders import notifications as order_notifications
from orders.models import OrderItem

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
    S.DELIVERED: "Delivered.",
    S.FAILED_ATTEMPT: "We couldn't deliver it this time. We'll try again.",
    S.RETURNED: "Returned to the sender.",
    S.CANCELLED: "Booking cancelled.",
}


def _event(parcel, status, *, by=None, note="", location="", public=True, latitude=None, longitude=None):
    return ParcelEvent.objects.create(
        parcel=parcel, status=status, note=note or (PUBLIC_NOTES.get(status, "") if public else ""),
        location=location, is_public=public, created_by=by, latitude=latitude, longitude=longitude,
    )


def price(parcel):
    """(Re)price a parcel from its own details. Never trusts prices sent by the browser."""
    q = quote(
        pickup_city=parcel.pickup_city, pickup_region=parcel.pickup_region,
        delivery_city=parcel.delivery_city, delivery_region=parcel.delivery_region,
        size=parcel.size, weight_kg=parcel.weight_kg, pickup_method=parcel.pickup_method,
        insured=parcel.insured, declared_value=parcel.declared_value,
    )
    parcel.route = q.route
    parcel.charged_weight_kg = q.charged_weight_kg
    parcel.delivery_fee = q.delivery_fee
    parcel.pickup_fee = q.pickup_fee
    parcel.insurance_fee = q.insurance_fee
    parcel.total = q.total
    return q


@transaction.atomic
def book(parcel, *, by, order_items=()):
    """Save a new parcel (built from the booking form) and tell the people involved."""
    price(parcel)
    parcel.sender = by
    if parcel.pickup_method == Parcel.PickupMethod.DROPOFF and parcel.dropoff_hub:
        parcel.pickup_address = parcel.dropoff_hub.address
    if parcel.payment_method == Parcel.PaymentMethod.MARKETPLACE:
        parcel.payment_status = Parcel.PaymentStatus.COVERED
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
            latitude=None, longitude=None):
    """Move a parcel to its next step. Raises ValueError if the step isn't allowed."""
    parcel = Parcel.objects.select_for_update().get(pk=parcel.pk)
    if new_status not in parcel.allowed_next():
        raise ValueError(
            f"A parcel that is {parcel.get_status_display().lower()} can't be marked "
            f"{Parcel.Status(new_status).label.lower()}." if new_status in S.values else "Unknown status."
        )
    if new_status == S.BOOKED:
        raise ValueError("A parcel is booked once its payment is confirmed.")
    if new_status == S.DELIVERED and not received_by.strip():
        raise ValueError("Enter the name of the person who received the parcel.")
    if new_status == S.FAILED_ATTEMPT and not note.strip():
        raise ValueError("Say why the delivery failed (e.g. receiver not answering).")

    fields = ["status", "updated_at"]
    parcel.status = new_status
    cash = parcel.cash_to_collect
    if (cash == "pickup" and new_status == S.PICKED_UP) or (cash == "delivery" and new_status == S.DELIVERED):
        parcel.payment_status = Parcel.PaymentStatus.PAID
        parcel.paid_at = timezone.now()
        parcel.cash_collected_by = rider or parcel.rider
        fields += ["payment_status", "paid_at", "cash_collected_by"]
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
        public_note = f"Delivered. Received by {parcel.received_by}."
    if latitude is None or longitude is None:
        latitude = longitude = None  # a position needs both
    event = _event(parcel, new_status, by=by, note=public_note, location=location.strip(),
                   latitude=latitude, longitude=longitude)
    _sync_order_items(parcel, new_status)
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
    """Keep the linked Wanzam order in step: collected = shipped, delivered = delivered."""
    if new_status not in (S.PICKED_UP, S.DELIVERED):
        return
    I = OrderItem.Status
    for item in parcel.order_items.select_related("order", "store"):
        if item.status == I.CANCELLED or item.order.status == item.order.Status.CANCELLED:
            continue
        steps = [I.SHIPPED] if new_status == S.PICKED_UP else [I.SHIPPED, I.DELIVERED]
        for step in steps:
            if step in item.allowed_next():
                item.set_status(step)
                order_notifications.item_status_changed(item)

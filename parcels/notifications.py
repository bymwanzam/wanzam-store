"""Texts and emails about parcels, sent after the database change is saved.

Who hears what:
  booked            sender (text + email), receiver (text, unless it's a Wanzam order: the shop already told them)
  picked up         sender
  out for delivery  receiver (with the rider's number and any cash to have ready)
  at pickup station receiver (text + email: where, opening hours, any cash to bring)
  failed attempt    receiver and sender
  delivered         sender (text + email)
  returned          sender (text + email)
  cancelled         sender (text + email), receiver if they had been told
For parcels carrying a Wanzam order, the order's own "shipped"/"delivered" messages reach the customer.
"""
import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

from core import sms
from core.models import SiteSettings
from core.tasks import run_later

from .models import Parcel

log = logging.getLogger(__name__)
S = Parcel.Status


def _amount(value):
    return f"{settings.CURRENCY} {value:,.2f}"


def _track_url(parcel):
    return f"{settings.SITE_URL}{parcel.get_tracking_url()}"


def _text(phone, message):
    sms.send(phone, f"{SiteSettings.name()}: {message}")


def _email(to, subject, headline, message, parcel):
    if not to:
        return
    context = {
        "parcel": parcel, "headline": headline, "message": message, "subject": subject,
        "url": _track_url(parcel), "SITE_NAME": SiteSettings.name(), "SITE_URL": settings.SITE_URL,
    }
    try:
        text = render_to_string("emails/parcel_update.txt", context)
        html = render_to_string("emails/parcel_update.html", context)
        msg = EmailMultiAlternatives(f"{SiteSettings.name()}: {subject}", text, settings.DEFAULT_FROM_EMAIL, [to])
        msg.attach_alternative(html, "text/html")
        msg.send()
    except Exception:  # noqa: BLE001 - messages must never break a delivery update
        log.exception("Could not email %r to %s", subject, to)


def _sender_email(parcel):
    return parcel.sender_email or parcel.sender.email


def _later(fn, parcel_id, *args):
    """Send after the transaction commits (in the background worker when BACKGROUND_TASKS is on)."""
    run_later(f"{fn.__module__}.{fn.__name__}", parcel_id, *args)


def _load(parcel_id):
    return Parcel.objects.select_related("sender", "rider__user", "dropoff_hub", "delivery_hub").get(pk=parcel_id)


# ---- Senders (run after commit) -------------------------------------------------

def _send_booked(parcel_id):
    p = _load(parcel_id)
    tn, url = p.tracking_number, _track_url(p)
    if p.pickup_method == Parcel.PickupMethod.DROPOFF and p.dropoff_hub:
        next_step = f"Please drop it off at {p.dropoff_hub.name}, {p.dropoff_hub.address} ({p.dropoff_hub.opening_hours})."
    else:
        next_step = "A rider will call you to collect it."
    cost = "" if p.is_marketplace else f", {_amount(p.total)}"
    _text(p.sender_phone, f"Parcel {tn} booked: {p.pickup_city} to {p.delivery_city}{cost}. {next_step} Track: {url}")
    _email(_sender_email(p), f"Parcel {tn} booked", "Your parcel is booked",
           f"Thank you! Your parcel to {p.receiver_name} in {p.delivery_city} is booked. {next_step} "
           f"Write the tracking number {tn} on the parcel, or print the label from your parcel page.", p)
    if not p.is_marketplace:
        pay = f" You'll pay {_amount(p.total)} on delivery." if p.payment_method == Parcel.PaymentMethod.CASH_RECEIVER else ""
        _text(p.receiver_phone, f"{p.sender_name} is sending you a parcel ({tn}).{pay} Track it: {url}")
        _email(p.receiver_email, f"A parcel is on its way to you ({tn})", "A parcel is coming your way",
               f"{p.sender_name} is sending you a parcel with {SiteSettings.name()} Parcels.{pay}", p)


def _send_update(parcel_id, status, note):
    p = _load(parcel_id)
    tn, url = p.tracking_number, _track_url(p)
    if status == S.PICKED_UP:
        _text(p.sender_phone, f"Parcel {tn} was collected and is on its way to {p.delivery_city}. Track: {url}")
    elif status == S.OUT_FOR_DELIVERY:
        rider = ""
        if p.rider:
            rider = f" Rider: {p.rider.user.first_name or p.rider.user}"
            rider += f", {p.rider.user.phone}." if p.rider.user.phone else "."
        cash = f" Please have {_amount(p.cash_at_delivery)} ready." if p.cash_at_delivery else ""
        _text(p.receiver_phone, f"Your parcel {tn} from {p.sender_name} is out for delivery today.{rider}{cash}")
    elif status == S.AT_STATION and p.delivery_hub:
        cash = f" Please bring {_amount(p.cash_at_delivery)} in cash." if p.cash_at_delivery else ""
        what = f"Your order {p.order.number}" if p.order_id else f"Your parcel {tn} from {p.sender_name}"
        message = (f"{what} is ready for collection at {p.delivery_hub.collect_line}. "
                   f"Come with your ID; it will be released to {p.receiver_name}.{cash}")
        _text(p.receiver_phone, message)
        _email(p.receiver_email or (p.order.email if p.order_id else ""), f"Ready for collection ({tn})",
               "Ready for collection", message, p)
    elif status == S.FAILED_ATTEMPT:
        _text(p.receiver_phone, f"We couldn't deliver parcel {tn}: {sms.shorten(note, 60)}. We'll try again. Track: {url}")
        _text(p.sender_phone, f"Delivery of parcel {tn} failed: {sms.shorten(note, 60)}. We'll try again.")
    elif status == S.DELIVERED:
        when = f"{p.delivered_at:%d %b, %H:%M}" if p.delivered_at else "today"
        _text(p.sender_phone, f"Parcel {tn} was delivered to {p.received_by} ({when}). Thank you for sending with us!")
        _email(_sender_email(p), f"Parcel {tn} delivered", "Your parcel was delivered",
               f"Your parcel to {p.delivery_city} was received by {p.received_by} on {when}.", p)
    elif status == S.RETURNED:
        _text(p.sender_phone, f"Parcel {tn} could not be delivered and was returned to you.")
        _email(_sender_email(p), f"Parcel {tn} returned", "Your parcel was returned",
               f"We couldn't deliver your parcel to {p.receiver_name}, so it was returned to you. {note}".strip(), p)
    elif status == S.CANCELLED:
        refund = " Your payment will be refunded." if p.payment_status == Parcel.PaymentStatus.PAID else ""
        _text(p.sender_phone, f"Parcel {tn} was cancelled.{refund}")
        _email(_sender_email(p), f"Parcel {tn} cancelled", "Your parcel booking was cancelled",
               f"The booking for your parcel to {p.receiver_name} was cancelled.{refund}", p)
        if not p.is_marketplace:
            _text(p.receiver_phone, f"The parcel {p.sender_name} was sending you ({tn}) was cancelled.")


# ---- Public hooks ----------------------------------------------------------------

def booked(parcel):
    _later(_send_booked, parcel.pk)


def status_changed(parcel, event):
    if event.status in (S.PICKED_UP, S.OUT_FOR_DELIVERY, S.AT_STATION, S.FAILED_ATTEMPT, S.DELIVERED, S.RETURNED,
                        S.CANCELLED):
        _later(_send_update, parcel.pk, event.status, event.note)

import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core.models import SiteSettings
from orders import notifications
from orders.models import Order
from parcels import services as parcel_services

from . import paystack
from .models import Payment

log = logging.getLogger(__name__)

PROVIDER = "paystack"
RECHECK_WINDOW = timedelta(hours=48)


def online_payments_enabled() -> bool:
    return paystack.configured()


def start_checkout(request, *, order=None, parcel=None) -> str:
    """Record a payment attempt and return the Paystack page to send the customer to."""
    target = order or parcel
    reference = paystack.new_reference()
    while Payment.objects.filter(reference=reference).exists():
        reference = paystack.new_reference()
    payment = Payment.objects.create(
        order=order, parcel=parcel, provider=PROVIDER, reference=reference,
        amount=target.total, currency=settings.CURRENCY,
    )
    if order:
        description, email = f"{SiteSettings.name()} order {order.number}", order.email
    else:
        description = f"{SiteSettings.name()} parcel {parcel.tracking_number}"
        email = parcel.sender_email or request.user.email
    try:
        return paystack.initialize(
            reference=reference, amount=payment.amount, description=description, email=email,
            callback_url=request.build_absolute_uri(reverse("payments:paystack_return")),
        )
    except paystack.PaystackError as exc:
        payment.status = Payment.Status.FAILED
        payment.raw_response = {"error": str(exc)}
        payment.save(update_fields=["status", "raw_response", "updated_at"])
        raise


def check(payment: Payment) -> Payment:
    """Ask Paystack about one payment and apply the answer. May raise PaystackError."""
    data = paystack.verify(payment.reference)
    return apply_result(payment.pk, paystack.interpret(data, payment.reference), data)


def check_recent(target) -> bool:
    """Before starting a new attempt, see whether an earlier one went through. Returns True if paid now."""
    pending = target.payments.filter(
        provider=PROVIDER, status=Payment.Status.INITIALIZED, created_at__gte=timezone.now() - RECHECK_WINDOW
    )
    for payment in pending[:3]:
        try:
            if check(payment).status == Payment.Status.SUCCESS:
                return True
        except paystack.PaystackError:
            continue
    return False


@transaction.atomic
def apply_result(payment_id, result: dict, raw: dict) -> Payment:
    """Record what Paystack said and mark the order or parcel paid only if it truly matches.

    `result` must come from Paystack's verify endpoint, never from the browser. Safe to call
    more than once: a confirmed payment is never changed again and messages go out once.
    """
    payment = Payment.objects.select_for_update().select_related("order", "parcel").get(pk=payment_id)
    if payment.status == Payment.Status.SUCCESS:
        return payment
    payment.raw_response = raw
    if result.get("channel"):
        payment.channel = result["channel"]
    target = payment.target
    state = result["state"]

    if state == paystack.SUCCESS:
        paid = result.get("amount")
        if payment.amount != target.total or paid != payment.amount:
            # Paid, but not what we asked for: keep for staff review, don't mark paid.
            log.warning("Payment %s amount mismatch: asked %s, Paystack reports %s, due %s",
                        payment.reference, payment.amount, paid, target.total)
            payment.status = Payment.Status.FAILED
        else:
            payment.status = Payment.Status.SUCCESS
            if payment.parcel_id:
                parcel_services.mark_paid(payment.parcel)  # sends messages only the first time
            elif payment.order.mark_paid():
                notifications.order_paid(payment.order)
    elif state == paystack.FAILED:
        payment.status = Payment.Status.FAILED
        if payment.order_id and not payment.order.is_paid:
            payment.order.payment_status = Order.PaymentStatus.FAILED
            payment.order.save(update_fields=["payment_status", "updated_at"])
    payment.save()
    return payment

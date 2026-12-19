import json
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from orders.models import Order

from . import paystack, services
from .models import Payment

log = logging.getLogger(__name__)


@login_required
def pay_order(request, number):
    """Send the customer to Paystack to pay for their order."""
    order = get_object_or_404(Order, number=number, user=request.user)
    if not order.awaiting_online_payment:
        return redirect(order)
    if services.check_recent(order):  # e.g. they approved the MoMo prompt but never came back
        messages.success(request, "Your earlier payment went through. Thank you for your order!")
        return redirect(order)
    try:
        return redirect(services.start_checkout(request, order=order))
    except paystack.PaystackError as exc:
        messages.error(request, f"Online payment could not start: {exc}")
        return redirect(order)


@login_required
def paystack_return(request):
    """Paystack sends the customer back here. We ignore what the address says and ask Paystack."""
    reference = (request.GET.get("reference") or request.GET.get("trxref") or "").strip()
    payment = get_object_or_404(
        Payment.objects.select_related("order", "parcel"),
        Q(order__user=request.user) | Q(parcel__sender=request.user), reference=reference, provider=services.PROVIDER,
    )
    try:
        payment = services.check(payment)
    except paystack.PaystackError as exc:
        log.warning("Paystack verify failed for %s: %s", reference, exc)
        messages.warning(request, "We couldn't confirm your payment yet. Use 'Check payment' on this page in a minute.")
        return redirect(payment.target)
    if payment.status == Payment.Status.SUCCESS:
        thanks = "Your parcel is booked." if payment.parcel_id else "Thank you for your order!"
        messages.success(request, f"Payment received. {thanks}")
    elif payment.status == Payment.Status.FAILED:
        messages.error(request, "The payment was not completed. You can try again from this page.")
    else:
        messages.info(request, "We're waiting for Paystack to confirm your payment. If you approved it on your "
                               "phone, use 'Check payment' on this page in a minute.")
    return redirect(payment.target)


@csrf_exempt
@require_POST
def paystack_webhook(request):
    """Paystack's signed event. Only a nudge: the payment is still confirmed with Paystack's verify call."""
    if not paystack.valid_signature(request.body, request.headers.get("x-paystack-signature", "")):
        return HttpResponse(status=401)
    try:
        event = json.loads(request.body)
    except ValueError:
        return HttpResponse(status=400)
    data = event.get("data") if isinstance(event, dict) else None
    if event.get("event") == "charge.success" and isinstance(data, dict):
        payment = Payment.objects.filter(reference=str(data.get("reference") or ""), provider=services.PROVIDER).first()
        if payment and payment.status == Payment.Status.INITIALIZED:
            try:
                services.check(payment)
            except paystack.PaystackError as exc:  # the scheduled check will try again
                log.warning("Paystack verify after webhook failed for %s: %s", payment.reference, exc)
    return HttpResponse(status=200)

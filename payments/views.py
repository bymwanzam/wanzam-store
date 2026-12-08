import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect

from orders.models import Order

from . import payswitch, services
from .models import Payment

log = logging.getLogger(__name__)


@login_required
def pay_order(request, number):
    """Send the customer to PaySwitch to pay for their order."""
    order = get_object_or_404(Order, number=number, user=request.user)
    if not order.awaiting_online_payment:
        return redirect(order)
    if services.check_recent(order):  # e.g. they approved the MoMo prompt but never came back
        messages.success(request, "Your earlier payment went through. Thank you for your order!")
        return redirect(order)
    try:
        return redirect(services.start_checkout(request, order=order))
    except payswitch.PaySwitchError as exc:
        messages.error(request, f"Online payment could not start: {exc}")
        return redirect(order)


@login_required
def payswitch_return(request):
    """PaySwitch sends the customer back here. We ignore what the address says and ask PaySwitch."""
    reference = (request.GET.get("transaction_id") or "").strip()
    payment = get_object_or_404(
        Payment.objects.select_related("order", "parcel"),
        Q(order__user=request.user) | Q(parcel__sender=request.user), reference=reference, provider=services.PROVIDER,
    )
    try:
        payment = services.check(payment)
    except payswitch.PaySwitchError as exc:
        log.warning("PaySwitch status check failed for %s: %s", reference, exc)
        messages.warning(request, "We couldn't confirm your payment yet. Use 'Check payment' on this page in a minute.")
        return redirect(payment.target)
    if payment.status == Payment.Status.SUCCESS:
        thanks = "Your parcel is booked." if payment.parcel_id else "Thank you for your order!"
        messages.success(request, f"Payment received. {thanks}")
    elif payment.status == Payment.Status.FAILED:
        messages.error(request, "The payment was not completed. You can try again from this page.")
    else:
        messages.info(request, "We're waiting for PaySwitch to confirm your payment. If you approved it on your "
                               "phone, use 'Check payment' on this page in a minute.")
    return redirect(payment.target)

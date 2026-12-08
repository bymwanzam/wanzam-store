from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from cart.cart import Cart

from . import notifications
from .forms import CheckoutForm
from .models import Order
from .services import CheckoutError, place_order


def _shown_subtotal(request):
    """The subtotal printed on the checkout page the customer submitted (None if missing or garbled)."""
    try:
        return Decimal(request.POST.get("expected_subtotal", ""))
    except (InvalidOperation, ValueError):
        return None


@login_required
def checkout(request):
    cart = Cart(request)
    lines = cart.lines()
    if cart.adjustments:
        # Stock changed since items were added: let the customer review before paying.
        for note in cart.adjustments:
            messages.warning(request, note)
        return redirect("cart:detail")
    if not lines:
        messages.info(request, "Your cart is empty.")
        return redirect("cart:detail")
    subtotal = Cart.subtotal_of(lines)
    shipping = Cart.shipping_for(subtotal)

    user = request.user
    last = user.orders.first()
    initial = {"full_name": user.get_full_name(), "email": user.email, "phone": user.phone}
    if last:
        initial.update(address=last.address, city=last.city, region=last.region, phone=last.phone or user.phone)

    form = CheckoutForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        details = {k: v for k, v in form.cleaned_data.items() if k != "payment_method"}
        try:
            order = place_order(
                user=user, cart=cart, details=details, payment_method=form.cleaned_data["payment_method"],
                expected_subtotal=_shown_subtotal(request),
            )
        except CheckoutError as exc:
            messages.error(request, str(exc))
            return redirect("cart:detail")
        cart.clear()
        notifications.order_placed(order)
        if order.payment_method == Order.PaymentMethod.ONLINE:
            return redirect("payments:pay_order", number=order.number)
        messages.success(request, "Thank you! Your order has been placed. Pay with cash when it arrives.")
        return redirect(order)

    return render(request, "orders/checkout.html", {
        "form": form, "lines": lines, "subtotal": subtotal, "shipping": shipping, "total": subtotal + shipping,
    })


@login_required
def order_list(request):
    orders = request.user.orders.prefetch_related("items")
    return render(request, "orders/list.html", {"orders": orders})


@login_required
def order_detail(request, number):
    order = get_object_or_404(Order.objects.prefetch_related("items__store"), number=number, user=request.user)
    return render(request, "orders/detail.html", {"order": order})


@login_required
@require_POST
def order_cancel(request, number):
    order = get_object_or_404(Order, number=number, user=request.user)
    if order.can_cancel:
        order.cancel()
        notifications.order_cancelled(order, by_customer=True)
        messages.success(request, f"Order {order.number} was cancelled.")
    else:
        messages.error(request, "This order can no longer be cancelled. Please contact us.")
    return redirect(order)

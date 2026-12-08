from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import F

from cart.cart import Cart
from catalog.models import FlashSale, Product

from .models import Order, OrderItem, money


class CheckoutError(Exception):
    pass


@transaction.atomic
def place_order(*, user, cart: Cart, details: dict, payment_method: str, expected_subtotal=None) -> Order:
    """Create an order from the cart, reserving stock. Raises CheckoutError if anything is unavailable.

    `expected_subtotal` is what the customer saw on the checkout page. If prices changed since
    (e.g. a flash sale ended or sold out), nothing is charged and they are asked to review.
    """
    wanted = {int(pid): qty for pid, qty in cart.data.items()}
    if not wanted:
        raise CheckoutError("Your cart is empty.")

    # Lock the rows so two customers can't buy the last unit at the same time.
    products = {
        p.pk: p
        for p in Product.objects.visible().select_for_update().select_related("store").filter(pk__in=wanted)
    }
    problems = []
    for pid, qty in wanted.items():
        p = products.get(pid)
        if p is None:
            problems.append("An item in your cart is no longer available.")
        elif p.stock < qty:
            problems.append(f"Only {p.stock} of {p.name} left in stock." if p.stock else f"{p.name} is sold out.")
    if problems:
        raise CheckoutError(" ".join(problems))

    # Lock live flash sales too, so the last discounted units can't be sold twice.
    flash = {
        f.product_id: f
        for f in FlashSale.objects.live().select_for_update().filter(product_id__in=products)
    }
    prices = {}
    for pid, qty in wanted.items():
        sale = flash.get(pid)
        prices[pid] = (sale.sale_price, sale) if sale and qty <= sale.remaining else (products[pid].price, None)
    subtotal = sum((money(prices[pid][0] * qty) for pid, qty in wanted.items()), Decimal("0.00"))
    if expected_subtotal is not None and subtotal != Decimal(expected_subtotal):
        raise CheckoutError(
            "Some prices changed while you were checking out (a flash sale may have ended or sold out). "
            "Please review your cart."
        )

    rate = Decimal(str(settings.MARKETPLACE_COMMISSION_PERCENT)) / 100
    order = Order.objects.create(user=user, payment_method=payment_method, **details)
    for pid, qty in wanted.items():
        p = products[pid]
        unit_price, sale = prices[pid]
        line_total = money(unit_price * qty)
        OrderItem.objects.create(
            order=order, product=p, store=p.store, product_name=p.name, flash_sale=sale,
            unit_price=unit_price, quantity=qty, line_total=line_total, commission=money(line_total * rate),
        )
        Product.objects.filter(pk=pid).update(stock=F("stock") - qty)
        if sale:
            FlashSale.objects.filter(pk=sale.pk).update(sold=F("sold") + qty)

    order.subtotal = subtotal
    order.shipping = Cart.shipping_for(subtotal)
    order.total = subtotal + order.shipping
    order.save(update_fields=["subtotal", "shipping", "total"])
    return order

from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import F

from cart.cart import Cart, parse_key
from catalog.models import FlashSale, Product, ProductVariant

from .models import CouponError, DeliveryRate, Order, OrderItem, money
from .pricing import find_coupon


class CheckoutError(Exception):
    pass


@transaction.atomic
def place_order(*, user, cart: Cart, details: dict, payment_method: str, expected_subtotal=None,
                coupon_code="") -> Order:
    """Create an order from the cart, reserving stock. Raises CheckoutError if anything is unavailable.

    `expected_subtotal` is what the customer saw on the checkout page. If prices changed since
    (e.g. a flash sale ended or sold out), nothing is charged and they are asked to review.
    `coupon_code` is checked again here (with the coupon row locked, so a limited code can't be
    used more times than allowed); if it can no longer be used the order is not placed.
    """
    wanted = [(parse_key(key), qty) for key, qty in cart.data.items()]
    wanted = [(pid, vid, qty) for (pid, vid), qty in wanted]
    if not wanted:
        raise CheckoutError("Your cart is empty.")

    # Lock the rows so two customers can't buy the last unit at the same time.
    product_ids = {pid for pid, _, _ in wanted}
    products = {
        p.pk: p for p in Product.objects.visible().select_for_update().select_related("store")
        .prefetch_related("variants").filter(pk__in=product_ids)
    }
    variants = {
        v.pk: v for v in ProductVariant.objects.select_for_update()
        .filter(pk__in={vid for _, vid, _ in wanted if vid}, product_id__in=products, is_active=True)
    }
    problems = []
    for pid, vid, qty in wanted:
        p = products.get(pid)
        v = variants.get(vid) if vid else None
        if p is None or (vid and v is None) or (not vid and p.has_variants):
            problems.append("An item in your cart is no longer available.")
            continue
        name, stock = (f"{p.name} ({v.name})", v.stock) if v else (p.name, p.stock)
        if stock < qty:
            problems.append(f"Only {stock} of {name} left in stock." if stock else f"{name} is sold out.")
    if problems:
        raise CheckoutError(" ".join(problems))

    # Lock live flash sales too, so the last discounted units can't be sold twice. Options of one
    # product share its sale's units, taken in cart order (the cart works it out the same way).
    flash = {f.product_id: f for f in FlashSale.objects.live().select_for_update().filter(product_id__in=products)}
    left = {pid: sale.remaining for pid, sale in flash.items()}
    lines = []
    for pid, vid, qty in wanted:
        p, v, sale = products[pid], variants.get(vid), flash.get(pid)
        if sale and qty <= left[pid]:
            left[pid] -= qty
            lines.append((p, v, qty, sale.sale_price, sale))
        else:
            lines.append((p, v, qty, v.unit_price if v else p.price, None))
    subtotal = sum((money(price * qty) for _, _, qty, price, _ in lines), Decimal("0.00"))
    if expected_subtotal is not None and subtotal != Decimal(expected_subtotal):
        raise CheckoutError(
            "Some prices changed while you were checking out (a flash sale may have ended or sold out). "
            "Please review your cart."
        )

    weight = sum((p.weight_kg * qty for p, _, qty, _, _ in lines), Decimal("0"))
    shipping = DeliveryRate.shipping_for(subtotal, details.get("region"), weight, details.get("pickup_station"))
    coupon, discount = None, Decimal("0.00")
    if coupon_code:
        try:
            coupon = find_coupon(coupon_code, subtotal, user, lock=True)
        except CouponError as exc:
            raise CheckoutError(f"{exc} Remove it or try another code.") from exc
        discount = coupon.discount_for(subtotal, shipping)

    rate = Decimal(str(settings.MARKETPLACE_COMMISSION_PERCENT)) / 100
    order = Order.objects.create(
        user=user, payment_method=payment_method, coupon=coupon, coupon_code=coupon.code if coupon else "",
        **details,
    )
    for p, v, qty, unit_price, sale in lines:
        line_total = money(unit_price * qty)
        OrderItem.objects.create(
            order=order, product=p, variant=v, store=p.store, flash_sale=sale,
            product_name=f"{p.name} - {v.name}" if v else p.name,
            unit_price=unit_price, quantity=qty, line_total=line_total, commission=money(line_total * rate),
        )
        Product.objects.filter(pk=p.pk).update(stock=F("stock") - qty)
        if v:
            ProductVariant.objects.filter(pk=v.pk).update(stock=F("stock") - qty)
        if sale:
            FlashSale.objects.filter(pk=sale.pk).update(sold=F("sold") + qty)

    order.subtotal = subtotal
    order.shipping = shipping
    order.discount = discount
    order.total = subtotal + shipping - discount
    order.save(update_fields=["subtotal", "shipping", "discount", "total"])
    return order

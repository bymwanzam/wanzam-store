from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from catalog.models import Product

from .cart import Cart


def _qty(request, default=1):
    try:
        return max(0, int(request.POST.get("quantity", default)))
    except (TypeError, ValueError):
        return default


def _back(request, fallback="cart:detail"):
    nxt = request.POST.get("next") or request.META.get("HTTP_REFERER")
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return redirect(nxt)
    return redirect(fallback)


def cart_detail(request):
    cart = Cart(request)
    lines = cart.lines()
    for note in cart.adjustments:
        messages.warning(request, note)
    subtotal = Cart.subtotal_of(lines)
    shipping = Cart.shipping_for(subtotal)
    free_over = Decimal(settings.FREE_SHIPPING_OVER)
    return render(request, "cart/detail.html", {
        "lines": lines, "subtotal": subtotal, "shipping": shipping, "total": subtotal + shipping,
        "item_count": sum(line.quantity for line in lines),
        # Progress towards free delivery, for the bar on the cart page.
        "free_left": max(free_over - subtotal, Decimal(0)),
        "free_percent": min(int(subtotal / free_over * 100), 100) if free_over > 0 else 100,
    })


@require_POST
def cart_add(request, product_id):
    product = get_object_or_404(Product.objects.visible(), pk=product_id)
    if not product.in_stock:
        messages.error(request, f"Sorry, {product.name} is out of stock.")
        return _back(request)
    cart = Cart(request)
    before = cart.data.get(str(product.pk), 0)
    cart.add(product, max(1, _qty(request)))
    after = cart.data.get(str(product.pk), 0)
    if after == before:
        messages.warning(request, f"Only {product.stock} of {product.name} available; you already have them all.")
    else:
        messages.success(request, f"Added {product.name} to your cart.")
    if request.POST.get("buy_now"):
        return redirect("orders:checkout")
    return _back(request)


@require_POST
def cart_update(request, product_id):
    product = get_object_or_404(Product, pk=product_id)
    Cart(request).set(product, _qty(request, 0))
    return redirect("cart:detail")


@require_POST
def cart_remove(request, product_id):
    Cart(request).remove(product_id)
    messages.info(request, "Item removed from your cart.")
    return redirect("cart:detail")

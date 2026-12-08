from decimal import Decimal

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from catalog.models import Product, ProductVariant
from orders.models import Coupon, CouponError, DeliveryRate
from orders.pricing import totals

from .cart import Cart, parse_key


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


def _likely_region(request):
    """The region of the customer's last order: our best guess for the delivery fee shown in the cart."""
    if request.user.is_authenticated:
        last = request.user.orders.exclude(region="").first()
        return last.region if last else None
    return None


def cart_detail(request):
    cart = Cart(request)
    lines = cart.lines()
    for note in cart.adjustments:
        messages.warning(request, note)
    subtotal = Cart.subtotal_of(lines)
    region = _likely_region(request)
    t = totals(subtotal, region, cart.coupon_code, request.user if request.user.is_authenticated else None)
    rate = DeliveryRate.objects.filter(region=region).first() if region else None
    free_over = rate.free_over if rate and rate.free_over is not None else DeliveryRate.default_free_over()
    return render(request, "cart/detail.html", {
        "lines": lines, "subtotal": subtotal, "shipping": t.shipping, "total": t.total, "totals": t,
        "region": region, "free_over": free_over,
        "item_count": sum(line.quantity for line in lines),
        # Progress towards free delivery, for the bar on the cart page.
        "free_left": max(free_over - subtotal, Decimal(0)) if t.shipping else Decimal(0),
        "free_percent": min(int(subtotal / free_over * 100), 100) if free_over > 0 else 100,
    })


@require_POST
def cart_add(request, product_id):
    product = get_object_or_404(Product.objects.visible(), pk=product_id)
    variant = None
    if product.has_variants:
        try:
            variant = product.variants.get(pk=int(request.POST.get("variant", "")), is_active=True)
        except (ValueError, ProductVariant.DoesNotExist):
            label = (product.variant_label or "an option").lower()
            messages.error(request, f"Please choose {label} first.")
            return redirect(product)
    name = f"{product.name} ({variant.name})" if variant else product.name
    stock = variant.stock if variant else product.stock
    if not stock:
        messages.error(request, f"Sorry, {name} is out of stock.")
        return _back(request)
    cart = Cart(request)
    before = cart.quantity_of(product, variant)
    cart.add(product, max(1, _qty(request)), variant)
    if cart.quantity_of(product, variant) == before:
        messages.warning(request, f"Only {stock} of {name} available; you already have them all.")
    else:
        messages.success(request, f"Added {name} to your cart.")
    if request.POST.get("buy_now"):
        return redirect("orders:checkout")
    return _back(request)


def _line_target(key):
    parsed = parse_key(key)
    if not parsed:
        return None, None
    pid, vid = parsed
    product = get_object_or_404(Product, pk=pid)
    variant = get_object_or_404(ProductVariant, pk=vid, product=product) if vid else None
    return product, variant


@require_POST
def cart_update(request, key):
    product, variant = _line_target(key)
    if product:
        Cart(request).set(product, _qty(request, 0), variant)
    return redirect("cart:detail")


@require_POST
def cart_remove(request, key):
    Cart(request).remove(key)
    messages.info(request, "Item removed from your cart.")
    return redirect("cart:detail")


@require_POST
def coupon_apply(request):
    cart = Cart(request)
    code = Coupon.clean_code(request.POST.get("code", ""))[:30]
    if not code:
        messages.error(request, "Enter a coupon code.")
        return redirect("cart:detail")
    user = request.user if request.user.is_authenticated else None
    t = totals(Cart.subtotal_of(cart.lines()), _likely_region(request), code, user)
    if t.coupon_problem and t.coupon_problem_reason != CouponError.MIN_SPEND:
        messages.error(request, t.coupon_problem)
        return redirect("cart:detail")
    cart.coupon_code = code  # a minimum-spend shortfall is kept, so it applies once they add more
    if t.coupon:
        messages.success(request, f"Code {code} applied: {t.coupon.summary()}.")
    else:
        messages.warning(request, t.coupon_problem)
    return redirect("cart:detail")


@require_POST
def coupon_remove(request):
    Cart(request).coupon_code = ""
    messages.info(request, "Coupon removed.")
    return redirect("cart:detail")

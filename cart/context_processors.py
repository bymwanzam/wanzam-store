from .cart import Cart


def cart(request):
    ctx = {"cart_count": Cart(request).count(), "wishlist_ids": frozenset()}
    if getattr(request, "user", None) is not None and request.user.is_authenticated:
        # Product cards use this to fill in the heart on saved items (one small query per page).
        ctx["wishlist_ids"] = frozenset(request.user.wishlist.values_list("product_id", flat=True))
    return ctx

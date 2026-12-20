from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Avg, Count, F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.http import require_POST

from stores.models import Store, StoreFollow

from .forms import ReviewForm
from .models import SOLD_ONLINE, Brand, Category, FlashSale, Product, Review, WishlistItem

SORTS = {
    "new": ("Newest", "-created_at"),
    "price_asc": ("Price: low to high", "price"),
    "price_desc": ("Price: high to low", "-price"),
    "name": ("Name A–Z", "name"),
}
PER_PAGE = 12


def _decimal(value):
    try:
        return Decimal(value) if value not in (None, "") else None
    except InvalidOperation:
        return None


def _filtered(request, qs):
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(
            Q(name__icontains=q) | Q(short_description__icontains=q)
            | Q(category__name__icontains=q) | Q(store__name__icontains=q) | Q(brand__name__icontains=q)
        )
    brands = [b for b in request.GET.getlist("brand") if b]
    if brands:
        qs = qs.filter(brand__slug__in=brands)
    lo, hi = _decimal(request.GET.get("min")), _decimal(request.GET.get("max"))
    if lo is not None:
        qs = qs.filter(price__gte=lo)
    if hi is not None:
        qs = qs.filter(price__lte=hi)
    if request.GET.get("in_stock"):
        qs = qs.filter(stock__gt=0)
    live_flash = FlashSale.objects.live().values("product_id")
    if request.GET.get("on_sale"):
        qs = qs.filter(Q(compare_at_price__gt=F("price")) | Q(pk__in=live_flash))
    if request.GET.get("flash"):
        qs = qs.filter(pk__in=live_flash)
    sort = request.GET.get("sort", "new")
    qs = qs.order_by(SORTS.get(sort, SORTS["new"])[1], "pk")
    return qs, {"q": q, "min": request.GET.get("min", ""), "max": request.GET.get("max", ""), "sort": sort,
                "brands": brands}


def _listing(request, qs, template_ctx):
    # Brands on offer here (before the other filters), for the Brand filter.
    brand_choices = Brand.objects.filter(pk__in=qs.order_by().values("brand_id")).only("name", "slug")
    qs, filters = _filtered(request, qs.select_related("store", "category").prefetch_related("variants"))
    page = Paginator(qs, PER_PAGE).get_page(request.GET.get("page"))
    page.object_list = FlashSale.attach(page.object_list)
    params = request.GET.copy()
    params.pop("page", None)
    ctx = {
        "page": page, "filters": filters, "sorts": SORTS, "querystring": params.urlencode(),
        "top_categories": Category.objects.filter(parent__isnull=True),
        "brand_choices": brand_choices,
    }
    ctx.update(template_ctx)
    return render(request, "catalog/product_list.html", ctx)


def product_list(request):
    if request.GET.get("q"):
        title = f'Results for "{request.GET["q"]}"'
    elif request.GET.get("flash"):
        title = "Flash sale"
    elif len(request.GET.getlist("brand")) == 1 and (brand := Brand.objects.filter(slug=request.GET["brand"]).first()):
        title = brand.name
    else:
        title = "Shop all products"
    return _listing(request, Product.objects.visible(), {"title": title})


def category(request, slug):
    cat = get_object_or_404(Category, slug=slug)
    qs = Product.objects.visible().filter(category_id__in=cat.descendant_ids())
    return _listing(request, qs, {"title": cat.name, "category": cat, "subcategories": cat.children.all()})


def _rating_bars(reviews, total):
    """[(5, count, percent), ... (1, count, percent)] for the review summary."""
    counts = dict(reviews.order_by().values_list("rating").annotate(n=Count("pk")))
    return [(star, counts.get(star, 0), round(100 * counts.get(star, 0) / total) if total else 0) for star in range(5, 0, -1)]


def product_detail(request, slug):
    product = get_object_or_404(
        Product.objects.visible().select_related("store", "category", "brand").prefetch_related("variants", "gallery"), slug=slug
    )
    reviews = product.reviews.select_related("user")
    stats = reviews.aggregate(avg=Avg("rating"), n=Count("pk"))
    related = FlashSale.attach(
        Product.objects.visible().filter(category=product.category).exclude(pk=product.pk)
        .select_related("store").prefetch_related("variants")[:4]
    )
    from cart.cart import Cart
    from orders.models import REGION_CHOICES, DeliveryRate
    from stores.performance import seller_performance

    user_review, region = None, ""
    if request.user.is_authenticated:
        user_review = reviews.filter(user=request.user).first()
        last = request.user.orders.exclude(region="").first()
        region = last.region if last else ""
    return render(request, "catalog/product_detail.html", {
        "product": product, "reviews": reviews[:20], "rating_avg": stats["avg"], "rating_count": stats["n"],
        "rating_bars": _rating_bars(reviews, stats["n"]),
        "related": related, "review_form": ReviewForm(instance=user_review), "user_review": user_review,
        "in_cart": Cart(request).quantity_of_product(product),
        "seller": seller_performance(product.store),
        **_follow_info(request, product.store),
        "regions": [r for r, _ in REGION_CHOICES], "region": region,
        # For the script that shows this item's delivery fee and dates for the chosen region.
        "delivery": {
            **DeliveryRate.script_rates(), "weight": str(product.weight_kg), "price": str(product.current_price),
            "symbol": settings.CURRENCY_SYMBOL,
        },
        "share_url": request.build_absolute_uri(product.get_absolute_url()),
    })


@login_required
@require_POST
def review_submit(request, slug):
    product = get_object_or_404(Product.objects.visible(), slug=slug)
    if product.store.owner_id == request.user.pk:
        messages.error(request, "You can't review your own product.")
        return redirect(product)
    existing = Review.objects.filter(product=product, user=request.user).first()
    form = ReviewForm(request.POST, instance=existing)
    if form.is_valid():
        review = form.save(commit=False)
        review.product, review.user = product, request.user
        review.save()
        messages.success(request, "Thanks for your review!")
    else:
        messages.error(request, "Please choose a rating from 1 to 5.")
    return redirect(f"{product.get_absolute_url()}#reviews")


def store_list(request):
    stores = (
        Store.objects.filter(status=Store.Status.APPROVED)
        .annotate(product_count=Count("products", filter=Q(products__is_active=True, products__sales_channel__in=SOLD_ONLINE)))
    )
    return render(request, "catalog/store_list.html", {"stores": stores})


def store_detail(request, slug):
    store = get_object_or_404(Store, slug=slug, status=Store.Status.APPROVED)
    products = Product.objects.visible().filter(store=store)
    return _listing(request, products, {"title": store.name, "store": store, "store_product_count": products.count(),
                                        **_follow_info(request, store)})


def _follow_info(request, store):
    user = request.user
    return {
        "followers": store.followers.count(),
        "following": user.is_authenticated and store.followers.filter(user=user).exists(),
        "own_store": user.is_authenticated and store.owner_id == user.pk,
    }


REVIEWS_PER_PAGE = 10


def store_profile(request, slug):
    """Seller profile: score, followers, how long they've sold, performance and every review of their products."""
    from orders.models import OrderItem
    from stores.performance import sales_band, seller_performance, selling_for

    store = get_object_or_404(Store, slug=slug, status=Store.Status.APPROVED)
    seller = seller_performance(store)
    reviews = Review.objects.filter(product__store=store).select_related("user", "product")
    page = Paginator(reviews, REVIEWS_PER_PAGE).get_page(request.GET.get("page"))
    # "Verified purchase": the reviewer received this product from an order.
    pairs = {(r.user_id, r.product_id) for r in page}
    bought = set(OrderItem.objects.filter(
        status=OrderItem.Status.DELIVERED, product_id__in={p for _, p in pairs},
        order__user_id__in={u for u, _ in pairs},
    ).values_list("order__user_id", "product_id"))
    for r in page:
        r.verified = (r.user_id, r.product_id) in bought
    return render(request, "catalog/store_profile.html", {
        "store": store, "seller": seller, "page": page, "review_count": page.paginator.count,
        "selling_for": selling_for(store.created_at), "sales": sales_band(seller["delivered"]),
        **_follow_info(request, store),
    })


@require_POST
def store_follow(request, slug):
    store = get_object_or_404(Store, slug=slug, status=Store.Status.APPROVED)
    back = _safe_next(request, reverse("catalog:store_profile", args=[store.slug]))
    if not request.user.is_authenticated:
        messages.info(request, "Sign in to follow stores.")
        return redirect(f"{reverse('accounts:login')}?{urlencode({'next': back})}")
    if store.owner_id == request.user.pk:
        return redirect(back)
    removed, _ = StoreFollow.objects.filter(user=request.user, store=store).delete()
    if not removed:
        StoreFollow.objects.get_or_create(user=request.user, store=store)
        messages.success(request, f"You're following {store.name}.")
    else:
        messages.info(request, f"You've unfollowed {store.name}.")
    return redirect(back)


# ---- Wishlist ----------------------------------------------------------------------

def _safe_next(request, fallback):
    nxt = request.POST.get("next") or request.META.get("HTTP_REFERER")
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return nxt
    return fallback


@login_required
def wishlist(request):
    items = request.user.wishlist.select_related("product__store", "product__category").prefetch_related("product__variants")
    products = FlashSale.attach(i.product for i in items if i.product.is_active and i.product.sold_online
                                  and i.product.store.status == Store.Status.APPROVED)
    return render(request, "catalog/wishlist.html", {"products": products})


@require_POST
def wishlist_toggle(request, product_id):
    product = get_object_or_404(Product.objects.visible(), pk=product_id)
    back = _safe_next(request, product.get_absolute_url())
    if not request.user.is_authenticated:
        # Can't save it before they sign in: send them to sign in, then back to the page they were on.
        messages.info(request, "Sign in to save items to your wishlist.")
        return redirect(f"{reverse('accounts:login')}?{urlencode({'next': back})}")
    removed, _ = WishlistItem.objects.filter(user=request.user, product=product).delete()
    if removed:
        messages.info(request, f"Removed {product.name} from your wishlist.")
    else:
        WishlistItem.objects.get_or_create(user=request.user, product=product)
        messages.success(request, f"Saved {product.name} to your wishlist.")
    return redirect(back)

from django.db.models import Count, F, Q
from django.shortcuts import render

from catalog.models import Category, FlashSale, Product

from .models import Banner
from stores.models import Store


def home(request):
    visible = Product.objects.visible().select_related("store").prefetch_related("variants")
    featured = list(visible.filter(is_featured=True)[:10])
    if len(featured) < 5:
        featured = list(visible[:10])
    categories = list(Category.objects.filter(parent__isnull=True)[:8])
    for c in categories:  # count includes subcategories
        c.n = Product.objects.visible().filter(category_id__in=c.descendant_ids()).count()
    flash_sales = list(
        FlashSale.objects.live().filter(product__in=Product.objects.visible().filter(stock__gt=0))
        .select_related("product__store").order_by("ends_at")[:10]
    )
    for sale in flash_sales:
        sale.product._flash_sale = sale
    next_flash = None if flash_sales else FlashSale.objects.upcoming().order_by("starts_at").first()
    context = {
        "banners": list(Banner.objects.live()[:8]),
        "flash_sales": flash_sales,
        "flash_ends": flash_sales[0].ends_at if flash_sales else None,  # the soonest-ending sale
        "next_flash": next_flash,
        "featured": FlashSale.attach(featured),
        "new_arrivals": FlashSale.attach(visible.order_by("-created_at")[:10]),
        "deals": FlashSale.attach(visible.filter(compare_at_price__gt=F("price")).order_by("-updated_at")[:5]),
        "categories": categories,
        "stores": Store.objects.filter(status=Store.Status.APPROVED).annotate(
            product_count=Count("products", filter=Q(products__is_active=True))
        ).order_by("-product_count")[:4],
    }
    return render(request, "core/home.html", context)


def about(request):
    return render(request, "core/about.html")


def contact(request):
    return render(request, "core/contact.html")


def sell(request):
    return render(request, "core/sell.html")

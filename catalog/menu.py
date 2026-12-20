"""The category menu: the bar under the header, its drop-down panels and the phone menu.

Built once and kept in the shared (database) cache, so a page costs one cache read instead of dozens of queries.
Category changes clear it at once (see signals below); new products and sales show up within MENU_TTL.
"""
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from stores.models import Store

from .models import SOLD_ONLINE, Brand, Category, Product

CACHE_KEY = "catalog:menu:v2"
MENU_TTL = 10 * 60
TOP_LEVEL = 14        # categories in the bar
PER_COLUMN = 7        # top brands / stores / products shown in a panel
SUB_LINKS = 6         # links under each subcategory heading


def category_menu():
    menu = cache.get(CACHE_KEY)
    if menu is None:
        menu = build_menu()
        cache.set(CACHE_KEY, menu, MENU_TTL)
    return menu


def clear_menu_cache():
    cache.delete(CACHE_KEY)


def build_menu():
    """[{name, url, icon, groups: [{name, url, links: [{name, url}]}], brands, stores, products}] as plain data."""
    cats = list(Category.objects.all())
    children = {}
    for c in cats:
        children.setdefault(c.parent_id, []).append(c)

    def subtree_ids(cat):
        ids, frontier = [cat.pk], [cat]
        while frontier:
            frontier = [k for c in frontier for k in children.get(c.pk, [])]
            ids += [c.pk for c in frontier]
        return ids

    def link(c):
        return {"name": c.name, "url": c.get_absolute_url()}

    sold = Sum("order_items__quantity", filter=~Q(order_items__status="cancelled"))
    menu = []
    for top in children.get(None, [])[:TOP_LEVEL]:
        ids = subtree_ids(top)
        products = (Product.objects.visible().filter(category_id__in=ids)
                    .annotate(sold=sold).order_by("-is_featured", "-sold", "-created_at")[:PER_COLUMN])
        stores = (Store.objects.filter(status=Store.Status.APPROVED)
                  .annotate(n=Count("products", filter=Q(products__is_active=True, products__sales_channel__in=SOLD_ONLINE,
                                                    products__category_id__in=ids)))
                  .filter(n__gt=0).order_by("-n", "name")[:PER_COLUMN])
        brands = (Brand.objects
                  .annotate(n=Count("products", filter=Q(products__in=Product.objects.visible().filter(category_id__in=ids))))
                  .filter(n__gt=0).order_by("-n", "name")[:PER_COLUMN])
        menu.append({
            **link(top),
            "slug": top.slug,
            "icon": top.menu_icon,
            "groups": [{**link(sub), "links": [link(c) for c in children.get(sub.pk, [])[:SUB_LINKS]]}
                       for sub in children.get(top.pk, [])],
            "brands": [{"name": b.name, "url": f"{top.get_absolute_url()}?brand={b.slug}"} for b in brands],
            "stores": [{"name": s.name, "url": s.get_absolute_url()} for s in stores],
            "products": [{"name": p.name, "url": p.get_absolute_url()} for p in products],
        })
    return menu


@receiver([post_save, post_delete], sender=Category)
@receiver([post_save, post_delete], sender=Brand)
def _category_changed(**kwargs):
    # After commit: other server processes must not rebuild from the old rows (see the deployment notes).
    transaction.on_commit(clear_menu_cache)

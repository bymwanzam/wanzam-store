from django.conf import settings

from catalog.models import Category
from core.models import SiteSettings


def site(request):
    site_settings, phones = SiteSettings.load()
    return {
        "SITE_NAME": site_settings.site_name,
        "site": site_settings,
        "contact_phones": phones,
        "CURRENCY_SYMBOL": settings.CURRENCY_SYMBOL,
        "FREE_SHIPPING_OVER": settings.FREE_SHIPPING_OVER,
        "nav_categories": Category.objects.filter(parent__isnull=True)[:8],
    }

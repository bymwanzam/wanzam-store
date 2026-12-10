from django.conf import settings

from catalog.menu import category_menu
from core.models import HelpTopic, SiteSettings


def site(request):
    site_settings, phones = SiteSettings.load()
    return {
        "SITE_NAME": site_settings.site_name,
        "site": site_settings,
        "contact_phones": phones,
        "CURRENCY_SYMBOL": settings.CURRENCY_SYMBOL,
        "FREE_SHIPPING_OVER": settings.FREE_SHIPPING_OVER,
        "category_menu": category_menu(),
        "help_topics": HelpTopic.shown(),
        # The shop's WhatsApp, else the first phone number that's on WhatsApp.
        "help_whatsapp": site_settings.whatsapp_link or next((p.whatsapp_link for p in phones if p.whatsapp_link), ""),
    }

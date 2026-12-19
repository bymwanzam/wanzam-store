from django.conf import settings

from catalog.menu import category_menu
from core.models import HelpTopic, SiteSettings


def _live_chat(request, site_settings):
    """The tawk.to widget for customers, only while chat is staffed. None otherwise."""
    user = getattr(request, "user", None)
    if user is not None and user.is_staff:
        return None
    seconds = site_settings.live_chat_seconds_left()
    if not seconds:
        return None
    property_id, widget_id = site_settings.live_chat_ids
    return {"src": f"https://embed.tawk.to/{property_id}/{widget_id}", "closes_in_ms": seconds * 1000}


def site(request):
    site_settings, phones = SiteSettings.load()
    return {
        "SITE_NAME": site_settings.site_name,
        "site": site_settings,
        "contact_phones": phones,
        "CURRENCY_SYMBOL": settings.CURRENCY_SYMBOL,
        "FREE_SHIPPING_OVER": settings.FREE_SHIPPING_OVER,
        "live_chat": _live_chat(request, site_settings),
        "IDLE_WARNING_SECONDS": settings.IDLE_WARNING_SECONDS,
        "IDLE_LOGOUT_SECONDS": settings.IDLE_LOGOUT_SECONDS,
        "category_menu": category_menu(),
        "help_topics": HelpTopic.shown(),
        "GOOGLE_SIGN_IN": bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET),
        # The shop's WhatsApp, else the first phone number that's on WhatsApp.
        "help_whatsapp": site_settings.whatsapp_link or next((p.whatsapp_link for p in phones if p.whatsapp_link), ""),
    }

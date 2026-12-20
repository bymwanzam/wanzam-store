import logging
from datetime import date

from django.conf import settings
from django import forms
from django.contrib import messages
from django.db.models import Count, F, Q
from django.http import HttpResponseServerError, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts import ratelimit as rl

from catalog.models import SOLD_ONLINE, Category, FlashSale, Product

from .models import Banner, HelpTopic, NewsletterSubscriber, SiteSettings
from stores.models import Store

log = logging.getLogger(__name__)


def csrf_failure(request, reason=""):
    """A form's security token was missing or out of date, usually a page left open across a sign-in or sign-out,
    or reopened with Back. Send the shopper back to where they were instead of showing a bare 403."""
    log.warning("CSRF failure on %s %s: %s", request.method, request.path, reason)
    messages.warning(request, "That page had expired, so nothing was changed. Please try again.")
    back = request.META.get("HTTP_REFERER", "")
    if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        back = "/"
    return redirect(back)


def server_error(request):
    """The friendly 500 page. It is rendered without the shop's context processors, because the database or
    a template may be what broke; the shop's name is looked up once and replaced by the setting if that fails too."""
    try:
        name = SiteSettings.load()[0].site_name
    except Exception:
        name = settings.SITE_NAME
    try:
        return HttpResponseServerError(render_to_string("500.html", {"SITE_NAME": name, "request": request}))
    except Exception:
        log.exception("The 500 page itself failed to render")
        return HttpResponseServerError("<h1>Sorry, something went wrong on our side.</h1><p>Please try again in a moment.</p>")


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
            product_count=Count("products", filter=Q(products__is_active=True, products__sales_channel__in=SOLD_ONLINE))
        ).order_by("-product_count")[:4],
    }
    return render(request, "core/home.html", context)


def about(request):
    return render(request, "core/about.html")


PRIVACY_UPDATED = date(2026, 12, 20)  # change this whenever templates/core/privacy.html changes


def privacy(request):
    return render(request, "core/privacy.html", {
        "updated": PRIVACY_UPDATED, "idle_minutes": max(1, settings.IDLE_LOGOUT_SECONDS // 60),
    })


def contact(request):
    return render(request, "core/contact.html")


def sell(request):
    return render(request, "core/sell.html")


def seller_guide(request):
    """How selling works, step by step. Figures come from the live settings so the guide stays true."""
    from parcels.models import Hub

    return render(request, "core/seller_guide.html", {
        "commission": settings.MARKETPLACE_COMMISSION_PERCENT,
        "hold_days": settings.PAYOUT_HOLD_DAYS,
        "has_stations": Hub.stations().exists(),
    })


def help_center(request):
    return render(request, "core/help.html", {"topics": HelpTopic.objects.filter(is_active=True)})


WELCOME_COOKIE = "wz_welcome"  # set once the welcome popup was closed or used, so it isn't shown again


class NewsletterForm(forms.Form):
    email = forms.EmailField(error_messages={"required": "Enter your email address.",
                                             "invalid": "Enter a valid email address."})
    consent = forms.BooleanField(error_messages={"required": "Tick the box to agree to receive our emails."})


def _back(request):
    back = request.META.get("HTTP_REFERER", "")
    if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        back = "/"
    return back


@require_POST
def newsletter_subscribe(request):
    """The welcome popup's sign-up. Answers in JSON for the popup, or redirects back with a message without JavaScript."""
    wants_json = "application/json" in request.headers.get("Accept", "")
    form = NewsletterForm(request.POST)
    ip = rl.client_ip(request)
    if rl.is_blocked(rl.NEWSLETTER_PER_IP, ip):
        error, status = "Too many sign-ups from your connection. Please try again later.", 429
    elif form.is_valid():
        rl.hit(rl.NEWSLETTER_PER_IP, ip)
        NewsletterSubscriber.subscribe(form.cleaned_data["email"])
        done = "You're on the list! Watch your inbox for our best deals."
        response = JsonResponse({"ok": True, "message": done}) if wants_json else redirect(_back(request))
        if not wants_json:
            messages.success(request, done)
        response.set_cookie(WELCOME_COOKIE, "1", max_age=365 * 24 * 3600, samesite="Lax", secure=request.is_secure())
        return response
    else:
        error, status = next(iter(form.errors.values()))[0], 400
    if wants_json:
        return JsonResponse({"ok": False, "error": error}, status=status)
    messages.error(request, error)
    return redirect(_back(request))


def newsletter_unsubscribe(request, token):
    """The link at the bottom of newsletter emails. Asks first, so link scanners in mailboxes can't unsubscribe anyone."""
    sub = get_object_or_404(NewsletterSubscriber, token=token)
    if request.method == "POST":
        sub.unsubscribe()
    return render(request, "core/newsletter_unsubscribe.html", {"sub": sub, "done": request.method == "POST"})

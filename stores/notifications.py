"""Tell a vendor when a payout is recorded (email + text, after the database commits)."""
from django.conf import settings
from django.urls import reverse

from orders.notifications import _amount, _later, _send, _text

from .models import Payout


def _send_payout(payout_id):
    payout = Payout.objects.select_related("store__owner").get(pk=payout_id)
    store = payout.store
    url = f"{settings.SITE_URL}{reverse('stores:payout_detail', args=[payout.pk])}"
    _send(f"You've been paid {_amount(payout.amount)}", [store.email or store.owner.email], "vendor_payout",
          {"payout": payout, "store": store, "items": payout.items.select_related("order"), "url": url})
    _text(store.phone or store.owner.phone,
          f"Payout of {_amount(payout.amount)} sent ({payout.get_method_display()}, ref {payout.reference}). "
          f"Details: {url}")


def payout_recorded(payout):
    _later(_send_payout, payout.pk)

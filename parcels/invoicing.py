"""Monthly invoices for business accounts.

make_invoices() bills each account for the parcels it booked in a calendar month (cancelled ones
excluded) that aren't on an invoice yet. It is safe to run more than once: an account gets one
invoice per month, and parcels already invoiced are skipped.
"""
import logging
from datetime import date, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from core.tasks import run_later

from .models import BusinessAccount, Invoice, Parcel

log = logging.getLogger(__name__)


def previous_month(today=None):
    first_this = (today or timezone.localdate()).replace(day=1)
    end = first_this - timedelta(days=1)
    return end.replace(day=1), end


def month_bounds(year, month):
    start = date(year, month, 1)
    end = (date(year + (month == 12), month % 12 + 1, 1)) - timedelta(days=1)
    return start, end


def _next_number(start):
    prefix = f"INV-{start:%Y%m}-"
    last = Invoice.objects.filter(number__startswith=prefix).order_by("-number").values_list("number", flat=True).first()
    n = int(last.rsplit("-", 1)[1]) + 1 if last else 1
    return f"{prefix}{n:04d}"


@transaction.atomic
def invoice_account(account, start, end):
    """Create the invoice for one account and month, or return None if there's nothing to bill."""
    if Invoice.objects.filter(account=account, period_start=start).exists():
        return None
    parcels = Parcel.objects.select_for_update().filter(
        business=account, invoice__isnull=True, created_at__date__gte=start, created_at__date__lte=end,
    ).exclude(status=Parcel.Status.CANCELLED)
    ids = list(parcels.values_list("pk", flat=True))
    if not ids:
        return None
    amount = Parcel.objects.filter(pk__in=ids).aggregate(s=Sum("total"))["s"]
    invoice = Invoice.objects.create(
        number=_next_number(start), account=account, period_start=start, period_end=end, amount=amount,
        due_date=timezone.localdate() + timedelta(days=account.payment_days),
    )
    Parcel.objects.filter(pk__in=ids).update(invoice=invoice)
    run_later("parcels.invoicing.send_invoice", invoice.pk)
    return invoice


def make_invoices(start=None, end=None):
    if start is None:
        start, end = previous_month()
    made = []
    for account in BusinessAccount.objects.exclude(status=BusinessAccount.Status.PENDING):
        invoice = invoice_account(account, start, end)
        if invoice:
            made.append(invoice)
    return made


def send_invoice(invoice_id):
    from django.core.mail import EmailMultiAlternatives
    from django.template.loader import render_to_string

    from core.models import SiteSettings

    invoice = Invoice.objects.select_related("account").get(pk=invoice_id)
    url = f"{settings.SITE_URL}{invoice.get_absolute_url()}"
    context = {"invoice": invoice, "account": invoice.account, "url": url, "SITE_NAME": SiteSettings.name(),
               "SITE_URL": settings.SITE_URL, "subject": f"Invoice {invoice.number}"}
    try:
        msg = EmailMultiAlternatives(
            f"{SiteSettings.name()} Parcels: invoice {invoice.number}",
            render_to_string("emails/parcel_invoice.txt", context), settings.DEFAULT_FROM_EMAIL, [invoice.account.email],
        )
        msg.attach_alternative(render_to_string("emails/parcel_invoice.html", context), "text/html")
        msg.send()
    except Exception:  # noqa: BLE001 - the invoice exists either way; staff can resend
        log.exception("Could not email invoice %s", invoice.number)

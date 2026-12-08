"""Business accounts: booking on account, credit limits and monthly invoices."""
from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core import mail
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from accounts.models import User

from . import services
from .invoicing import make_invoices, month_bounds
from .models import BusinessAccount, Invoice, Parcel
from .tests import ParcelTestCase

S = Parcel.Status


class BusinessAccountTests(ParcelTestCase):
    def setUp(self):
        super().setUp()
        self.account = BusinessAccount.objects.create(
            name="Kente Co", contact_name="Ama", email="bills@kente.test", phone="0240000001", address="Osu, Accra",
            status=BusinessAccount.Status.APPROVED,
        )
        self.account.members.add(self.sender)

    def book_on_account(self, **kw):
        resp = self.book(payment_method="invoice", **kw)
        return resp, Parcel.objects.order_by("-pk").first()

    def test_apply(self):
        self.client.force_login(self.other)
        resp = self.client.post(reverse("parcels:business"), {
            "name": "Shop", "contact_name": "Yaw", "email": "y@x.com", "phone": "0241112222", "address": "Kumasi",
        })
        self.assertRedirects(resp, reverse("parcels:business"))
        account = BusinessAccount.objects.get(name="Shop")
        self.assertEqual(account.status, "pending")
        self.assertIn(self.other, account.members.all())
        # Not approved yet: no "bill my account" choice.
        form = self.client.get(reverse("parcels:book")).context["form"]
        self.assertNotIn("invoice", [v for v, _ in form.fields["payment_method"].choices])

    def test_book_on_account(self):
        self.client.force_login(self.sender)
        form = self.client.get(reverse("parcels:book")).context["form"]
        self.assertIn("invoice", [v for v, _ in form.fields["payment_method"].choices])
        resp, parcel = self.book_on_account()
        self.assertRedirects(resp, parcel.get_absolute_url())
        self.assertEqual((parcel.business, parcel.status, parcel.payment_status), (self.account, S.BOOKED, "unpaid"))
        self.assertIsNone(parcel.cash_to_collect)  # nothing for the rider to collect

    def test_credit_limit(self):
        self.account.credit_limit = Decimal("60")
        self.account.save()
        _, first = self.book_on_account()  # 55 + 10 pickup = 65 > 60
        self.assertIsNone(first)
        self.account.credit_limit = Decimal("100")
        self.account.save()
        _, first = self.book_on_account()
        self.assertEqual(first.total, Decimal("65.00"))
        resp, _ = self.book_on_account()  # another 65 would pass the 100 limit
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Parcel.objects.count(), 1)

    def test_suspended_account_cannot_be_billed(self):
        self.account.status = BusinessAccount.Status.SUSPENDED
        self.account.save()
        self.book_on_account()
        self.assertFalse(Parcel.objects.exists())

    def test_monthly_invoice(self):
        _, a = self.book_on_account()
        _, b = self.book_on_account()
        _, c = self.book_on_account()
        services.cancel(c, by=self.sender)
        last_month = timezone.now() - timedelta(days=32)
        Parcel.objects.filter(pk__in=[a.pk, b.pk, c.pk]).update(created_at=last_month)
        start, end = month_bounds(last_month.year, last_month.month)
        with self.captureOnCommitCallbacks(execute=True):
            made = make_invoices(start, end)
        self.assertEqual(len(made), 1)
        invoice = made[0]
        self.assertEqual(invoice.amount, a.total + b.total)
        self.assertEqual(set(invoice.parcels.all()), {a, b})
        self.assertTrue(invoice.number.startswith(f"INV-{start:%Y%m}-"))
        self.assertEqual(mail.outbox[-1].to, ["bills@kente.test"])
        self.assertEqual(make_invoices(start, end), [])  # running it again does nothing

        a.refresh_from_db()
        self.assertFalse(a.can_cancel)  # on an invoice
        page = self.client.get(invoice.get_absolute_url())
        self.assertContains(page, a.tracking_number)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(invoice.get_absolute_url()).status_code, 404)

        invoice.mark_paid("BANK-1")
        a.refresh_from_db()
        self.assertEqual(a.payment_status, "paid")
        self.assertEqual(self.account.owed(), 0)

    def test_this_months_parcels_wait_for_next_invoice(self):
        self.book_on_account()
        out = StringIO()
        call_command("make_invoices", stdout=out)
        self.assertIn("0 invoice(s)", out.getvalue())
        self.assertFalse(Invoice.objects.exists())

    def test_business_page_and_admin(self):
        self.book_on_account()
        resp = self.client.get(reverse("parcels:business"))
        self.assertEqual(resp.context["unbilled_count"], 1)
        boss = User.objects.create_superuser("boss@x.com", "pw-12345!")
        self.client.force_login(boss)
        for name in ["admin:parcels_businessaccount_changelist", "admin:parcels_invoice_changelist"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)

"""Vendor payouts: balances, recording a payout, and what vendors and staff can see."""
from datetime import timedelta
from decimal import Decimal

from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from core import sms
from core.tests import MarketplaceTestCase
from orders.models import Order, OrderItem
from stores import payouts
from stores.models import Payout, Store


@override_settings(PAYOUT_HOLD_DAYS=3)
class PayoutTests(MarketplaceTestCase):
    def setUp(self):
        super().setUp()
        self.store_a.payout_method, self.store_a.momo_network = "momo", "mtn"
        self.store_a.account_name, self.store_a.account_number = "Store A Ltd", "0241234567"
        self.store_a.phone = "0207777777"
        self.store_a.save()

    def order(self, product, qty=1, *, paid=True, status=OrderItem.Status.DELIVERED, days_ago=5):
        order = Order.objects.create(
            user=self.shopper, full_name="C", email="c@x.com", phone="0240000000", address="x", city="Accra",
            payment_status=Order.PaymentStatus.PAID if paid else Order.PaymentStatus.UNPAID,
        )
        line = product.price * qty
        item = OrderItem.objects.create(
            order=order, product=product, store=product.store, product_name=product.name, unit_price=product.price,
            quantity=qty, line_total=line, commission=line / 10, status=status,
            delivered_at=timezone.now() - timedelta(days=days_ago) if status == OrderItem.Status.DELIVERED else None,
        )
        return item

    def test_balances(self):
        self.order(self.pa)                                   # 90 available
        self.order(self.pa, days_ago=1)                       # 90 on hold
        self.order(self.pa, paid=False)                       # 90 waiting for payment (cash not in yet)
        self.order(self.pa, status=OrderItem.Status.SHIPPED)  # 90 on the way
        self.order(self.pa, status=OrderItem.Status.CANCELLED)
        self.order(self.pb)                                   # another store
        b = payouts.balances(self.store_a)
        self.assertEqual(
            (b["available"], b["on_hold"], b["awaiting_payment"], b["on_the_way"], b["paid_out"]),
            (Decimal("90.00"), Decimal("90.00"), Decimal("90.00"), Decimal("90.00"), Decimal("0.00")),
        )
        self.assertEqual(payouts.owed_by_store(), {
            self.store_a.pk: (Decimal("90.00"), 1), self.store_b.pk: (Decimal("45.00"), 1),
        })

    def test_record_payout_pays_each_item_once_and_notifies(self):
        a1, a2 = self.order(self.pa), self.order(self.pa, 2)
        later = self.order(self.pa, days_ago=0)
        with self.captureOnCommitCallbacks(execute=True):
            payout = payouts.record_payout(self.store_a, method="momo", reference="MP123", by=self.vendor_b)
        self.assertEqual(payout.amount, Decimal("270.00"))
        self.assertEqual(payout.paid_to, "MTN MoMo 0241234567 (Store A Ltd)")
        self.assertEqual(set(payout.items.all()), {a1, a2})
        later.refresh_from_db()
        self.assertIsNone(later.payout)
        self.assertEqual(payouts.balances(self.store_a)["available"], Decimal("0.00"))
        with self.assertRaises(payouts.PayoutError):
            payouts.record_payout(self.store_a, method="momo", reference="again")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("270.00", mail.outbox[0].subject)
        self.assertEqual(sms.outbox[-1]["to"], "233207777777")
        self.assertIn("MP123", sms.outbox[-1]["message"])

    def test_amount_changed_while_staff_was_looking(self):
        self.order(self.pa)
        with self.assertRaisesMessage(payouts.PayoutError, "changed"):
            payouts.record_payout(self.store_a, method="momo", reference="X", expected_amount="10.00")
        self.assertFalse(Payout.objects.exists())

    def test_reference_is_required(self):
        self.order(self.pa)
        with self.assertRaises(payouts.PayoutError):
            payouts.record_payout(self.store_a, method="momo", reference="  ")

    def test_delivered_at_is_set_when_delivered(self):
        item = self.order(self.pa, status=OrderItem.Status.SHIPPED)
        item.set_status(OrderItem.Status.DELIVERED)
        self.assertIsNotNone(item.delivered_at)

    def test_order_with_paid_out_items_cannot_be_cancelled(self):
        item = self.order(self.pa)
        payouts.record_payout(self.store_a, method="momo", reference="R1")
        with self.assertRaises(ValueError):
            item.order.cancel()
        item.refresh_from_db()
        self.assertEqual(item.status, OrderItem.Status.DELIVERED)

    def test_admin_balances_and_pay(self):
        self.order(self.pa)
        admin = User.objects.create_superuser("boss@x.com", "pw-12345!")
        self.client.force_login(admin)
        resp = self.client.get(reverse("admin:stores_payout_balances"))
        self.assertContains(resp, "Store A")
        self.assertContains(resp, "MTN MoMo 0241234567")
        url = reverse("admin:stores_payout_pay", args=[self.store_a.pk])
        self.assertContains(self.client.get(url), "90.00")
        resp = self.client.post(url, {"method": "momo", "reference": "MP9", "expected_amount": "90.00"})
        payout = Payout.objects.get()
        self.assertRedirects(resp, reverse("admin:stores_payout_change", args=[payout.pk]))
        self.assertEqual(payout.recorded_by, admin)
        self.assertEqual(self.client.get(reverse("admin:stores_payout_changelist")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:stores_payout_change", args=[payout.pk])).status_code, 200)

    def test_vendor_pages(self):
        self.order(self.pa)
        payout = payouts.record_payout(self.store_a, method="momo", reference="MP77")
        self.client.force_login(self.vendor_a)
        resp = self.client.get(reverse("stores:payouts"))
        self.assertContains(resp, "MP77")
        self.assertContains(self.client.get(payout.get_absolute_url()), "Phone")
        # Another vendor can't see it.
        self.client.force_login(self.vendor_b)
        self.assertEqual(self.client.get(payout.get_absolute_url()).status_code, 404)
        self.assertContains(self.client.get(reverse("stores:payouts")), "Add your payout details")

    def test_vendor_saves_payout_details(self):
        self.client.force_login(self.vendor_b)
        url = reverse("stores:settings")
        resp = self.client.post(url, {"section": "payout", "payout-payout_method": "momo",
                                      "payout-account_name": "B", "payout-account_number": "0241112222"})
        self.assertContains(resp, "Choose your Mobile Money network")
        resp = self.client.post(url, {"section": "payout", "payout-payout_method": "bank", "payout-bank_name": "GCB Osu",
                                      "payout-account_name": "Store B", "payout-account_number": "1234567890"})
        self.assertRedirects(resp, reverse("stores:payouts"))
        self.store_b.refresh_from_db()
        self.assertEqual(self.store_b.payout_details, "GCB Osu 1234567890 (Store B)")
        # Saving the store section doesn't need the payout fields.
        resp = self.client.post(url, {"section": "store", "name": "Store B", "email": "b@x.com"})
        self.assertRedirects(resp, url)

    def test_staff_without_permission_cannot_pay(self):
        self.order(self.pa)
        staff = User.objects.create_user("s@x.com", "pw-12345!", is_staff=True)
        from django.contrib.auth.models import Permission

        staff.user_permissions.add(Permission.objects.get(codename="view_payout"))
        self.client.force_login(staff)
        resp = self.client.post(reverse("admin:stores_payout_pay", args=[self.store_a.pk]),
                                {"method": "momo", "reference": "X", "expected_amount": "90.00"})
        self.assertRedirects(resp, reverse("admin:stores_payout_balances"))
        self.assertFalse(Payout.objects.exists())

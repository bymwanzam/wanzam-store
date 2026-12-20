import hashlib
import hmac
import json
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

import requests

from django.core import mail
from django.core.management import call_command
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from core import sms
from catalog.models import Category, Product
from orders.models import Order, OrderItem
from payments import paystack
from payments.models import Payment
from stores.models import Store

PAYSTACK = {"PAYSTACK_SECRET_KEY": "sk_test_123"}
CHECKOUT_URL = "https://checkout.paystack.com/abc123"


def approved(payment, **overrides):
    """What Paystack's verify endpoint says about a successful payment."""
    data = {"status": "success", "reference": payment.reference, "amount": int(payment.amount * 100),
            "currency": "GHS", "channel": "mobile_money", "gateway_response": "Approved"}
    data.update(overrides)
    return {"status": True, "message": "Verification successful", "data": data}


def reply(payment, status, **extra):
    return {"status": True, "data": {"status": status, "reference": payment.reference, "amount": 100, **extra}}


@override_settings(SMS_BACKEND="locmem", PAYSTACK_SECRET_KEY="")  # no online payments unless a test turns them on
class MarketplaceTestCase(TestCase):
    def setUp(self):
        sms.outbox.clear()

    @classmethod
    def setUpTestData(cls):
        cls.cat = Category.objects.create(name="Gadgets")
        cls.vendor_a = User.objects.create_user("a@x.com", "pw-12345!", first_name="A")
        cls.vendor_b = User.objects.create_user("b@x.com", "pw-12345!", first_name="B")
        cls.shopper = User.objects.create_user("c@x.com", "pw-12345!", first_name="C")
        cls.store_a = Store.objects.create(owner=cls.vendor_a, name="Store A", status=Store.Status.APPROVED)
        cls.store_b = Store.objects.create(owner=cls.vendor_b, name="Store B", status=Store.Status.APPROVED)
        cls.pa = Product.objects.create(store=cls.store_a, category=cls.cat, name="Phone", price=Decimal("100.00"), stock=3)
        cls.pb = Product.objects.create(store=cls.store_b, category=cls.cat, name="Speaker", price=Decimal("50.00"), stock=10)

    def add(self, product, qty=1):
        return self.client.post(reverse("cart:add", args=[product.pk]), {"quantity": qty})

    def checkout(self, method="cod"):
        return self.client.post(reverse("orders:checkout"), {
            "full_name": "Ama Mensah", "email": "c@x.com", "phone": "0240000000",
            "address": "1 Main St", "city": "Accra", "region": "Greater Accra", "payment_method": method,
        })


class CartAndCheckoutTests(MarketplaceTestCase):
    def test_cart_quantity_is_capped_at_stock(self):
        self.add(self.pa, 10)
        self.assertEqual(self.client.session["cart"], {str(self.pa.pk): 3})

    def test_checkout_requires_login(self):
        self.add(self.pa)
        resp = self.client.get(reverse("orders:checkout"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("accounts:login"), resp["Location"])

    def test_cod_checkout_creates_split_order_and_reserves_stock(self):
        self.client.force_login(self.shopper)
        self.add(self.pa, 2)
        self.add(self.pb, 1)
        resp = self.checkout()
        order = Order.objects.get()
        self.assertRedirects(resp, order.get_absolute_url())
        self.assertEqual(order.subtotal, Decimal("250.00"))
        self.assertEqual(order.shipping, Decimal("20.00"))  # under the free-delivery threshold
        self.assertEqual(order.total, Decimal("270.00"))
        self.assertEqual(set(order.items.values_list("store__name", flat=True)), {"Store A", "Store B"})
        self.assertEqual(order.items.get(store=self.store_a).commission, Decimal("20.00"))  # 10%
        self.pa.refresh_from_db()
        self.assertEqual(self.pa.stock, 1)
        self.assertEqual(self.client.session["cart"], {})

    def test_checkout_fails_when_stock_ran_out(self):
        self.client.force_login(self.shopper)
        self.add(self.pa, 3)
        Product.objects.filter(pk=self.pa.pk).update(stock=1)
        resp = self.checkout()
        self.assertRedirects(resp, reverse("cart:detail"), fetch_redirect_response=False)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.client.session["cart"], {str(self.pa.pk): 1})
        # After reviewing the adjusted cart, checkout goes through for what's left.
        self.checkout()
        self.assertEqual(Order.objects.get().items.get().quantity, 1)

    def test_place_order_rejects_quantity_above_locked_stock(self):
        """Stock can change between viewing the cart and submitting; the locked re-check catches it."""
        from orders.services import CheckoutError, place_order

        Product.objects.filter(pk=self.pa.pk).update(stock=1)

        class FakeCart:
            data = {str(self.pa.pk): 2}

        with self.assertRaises(CheckoutError):
            place_order(user=self.shopper, cart=FakeCart(), details={
                "full_name": "x", "email": "c@x.com", "phone": "1", "address": "a", "city": "c",
            }, payment_method="cod")
        self.assertFalse(Order.objects.exists())

    def test_online_option_hidden_without_keys(self):
        self.client.force_login(self.shopper)
        self.add(self.pa)
        resp = self.checkout(method="online")
        self.assertEqual(resp.status_code, 200)  # form error: not a valid choice
        self.assertFalse(Order.objects.exists())

    def test_customer_cancel_restocks(self):
        self.client.force_login(self.shopper)
        self.add(self.pa, 2)
        self.checkout()
        order = Order.objects.get()
        self.client.post(reverse("orders:cancel", args=[order.number]))
        order.refresh_from_db()
        self.pa.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(self.pa.stock, 3)

    def test_customers_cannot_see_other_customers_orders(self):
        self.client.force_login(self.shopper)
        self.add(self.pa)
        self.checkout()
        order = Order.objects.get()
        self.client.force_login(self.vendor_b)
        self.assertEqual(self.client.get(order.get_absolute_url()).status_code, 404)


class VendorTests(MarketplaceTestCase):
    def test_pending_store_products_are_hidden(self):
        Store.objects.filter(pk=self.store_b.pk).update(status=Store.Status.PENDING)
        self.assertEqual(self.client.get(self.pb.get_absolute_url()).status_code, 404)
        self.client.force_login(self.vendor_b)
        self.assertRedirects(self.client.get(reverse("stores:dashboard")), reverse("stores:pending"))

    def test_vendor_cannot_edit_another_vendors_product(self):
        self.client.force_login(self.vendor_a)
        self.assertEqual(self.client.get(reverse("stores:product_edit", args=[self.pb.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("stores:product_delete", args=[self.pb.pk])).status_code, 404)
        self.assertTrue(Product.objects.filter(pk=self.pb.pk).exists())

    def test_vendor_creates_product_in_own_store(self):
        self.client.force_login(self.vendor_a)
        resp = self.client.post(reverse("stores:product_create"), {
            "name": "Charger", "category": self.cat.pk, "price": "30.00", "stock": 5, "is_active": "on",
        })
        self.assertRedirects(resp, reverse("stores:product_list"))
        self.assertEqual(Product.objects.get(name="Charger").store, self.store_a)

    def test_vendor_sees_and_updates_only_own_items(self):
        self.client.force_login(self.shopper)
        self.add(self.pa)
        self.add(self.pb)
        self.checkout()
        order = Order.objects.get()
        item_b = order.items.get(store=self.store_b)

        self.client.force_login(self.vendor_a)
        detail = self.client.get(reverse("stores:order_detail", args=[order.number]))
        self.assertEqual([i.product_name for i in detail.context["items"]], ["Phone"])
        resp = self.client.post(reverse("stores:item_status", args=[item_b.pk]), {"status": "processing"})
        self.assertEqual(resp.status_code, 404)

        self.client.force_login(self.vendor_b)
        for status in ["processing", "shipped"]:
            self.client.post(reverse("stores:item_status", args=[item_b.pk]), {"status": status})
        item_b.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(item_b.status, OrderItem.Status.SHIPPED)
        self.assertEqual(order.status, Order.Status.PROCESSING)  # store A's item is still pending

    def test_item_status_cannot_skip_steps(self):
        self.client.force_login(self.shopper)
        self.add(self.pb)
        self.checkout()
        item = OrderItem.objects.get()
        self.client.force_login(self.vendor_b)
        self.client.post(reverse("stores:item_status", args=[item.pk]), {"status": "delivered"})
        item.refresh_from_db()
        self.assertEqual(item.status, OrderItem.Status.PENDING)


@override_settings(**PAYSTACK)
class PaystackTests(MarketplaceTestCase):
    def place_online_order(self):
        self.client.force_login(self.shopper)
        self.add(self.pa)
        with mock.patch("payments.paystack.initialize", return_value=CHECKOUT_URL) as initiate:
            resp = self.checkout(method="online")
            order = Order.objects.get()
            self.assertRedirects(resp, reverse("payments:pay_order", args=[order.number]), fetch_redirect_response=False)
            resp = self.client.get(resp["Location"])
        self.assertEqual(resp["Location"], CHECKOUT_URL)
        payment = Payment.objects.get(order=order)
        kwargs = initiate.call_args.kwargs
        self.assertEqual((kwargs["reference"], kwargs["amount"], kwargs["email"]),
                         (payment.reference, Decimal("120.00"), order.email))
        self.assertTrue(kwargs["callback_url"].endswith(reverse("payments:paystack_return")))
        return order, payment

    def come_back(self, payment, reply, **query):
        with mock.patch("payments.paystack.verify", return_value=reply):
            return self.client.get(reverse("payments:paystack_return"), {"reference": payment.reference, **query})

    def test_paid_only_after_paystack_confirms(self):
        order, payment = self.place_online_order()  # 100 + 20 delivery = GHS 120.00
        self.assertEqual((payment.reference[:2], payment.provider), ("BM", "paystack"))
        resp = self.come_back(payment, approved(payment, channel="MTN"), trxref=payment.reference)
        self.assertRedirects(resp, order.get_absolute_url())
        order.refresh_from_db()
        payment.refresh_from_db()
        self.assertTrue(order.is_paid)
        self.assertEqual((payment.status, payment.channel), (Payment.Status.SUCCESS, "MTN"))

    def test_the_return_address_alone_proves_nothing(self):
        order, payment = self.place_online_order()
        # The browser claims success but Paystack says it's still waiting for the MoMo approval.
        self.come_back(payment, reply(payment, "ongoing"), status="success")
        order.refresh_from_db()
        payment.refresh_from_db()
        self.assertFalse(order.is_paid)
        self.assertEqual(payment.status, Payment.Status.INITIALIZED)

    def test_wrong_amount_is_not_accepted(self):
        order, payment = self.place_online_order()
        self.come_back(payment, approved(payment, amount=100))
        order.refresh_from_db()
        payment.refresh_from_db()
        self.assertFalse(order.is_paid)
        self.assertEqual(payment.status, Payment.Status.FAILED)

    def test_declined_payment_can_be_retried(self):
        order, payment = self.place_online_order()
        self.come_back(payment, reply(payment, "failed", gateway_response="Insufficient funds"))
        order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PaymentStatus.FAILED)
        self.assertTrue(order.awaiting_online_payment)
        with mock.patch("payments.paystack.initialize", return_value=CHECKOUT_URL):
            resp = self.client.get(reverse("payments:pay_order", args=[order.number]))
        self.assertEqual(resp["Location"], CHECKOUT_URL)
        self.assertEqual(order.payments.count(), 2)

    def test_pay_again_first_checks_the_earlier_attempt(self):
        order, payment = self.place_online_order()
        with mock.patch("payments.paystack.verify", return_value=approved(payment)), \
                mock.patch("payments.paystack.initialize") as initiate:
            resp = self.client.get(reverse("payments:pay_order", args=[order.number]))
        initiate.assert_not_called()  # no second charge
        self.assertRedirects(resp, order.get_absolute_url(), fetch_redirect_response=False)
        order.refresh_from_db()
        self.assertTrue(order.is_paid)

    def test_someone_elses_transaction_is_not_found(self):
        order, payment = self.place_online_order()
        self.client.force_login(self.vendor_a)
        with mock.patch("payments.paystack.verify") as status:
            resp = self.client.get(reverse("payments:paystack_return"), {"reference": payment.reference})
        self.assertEqual(resp.status_code, 404)
        status.assert_not_called()

    def test_paystack_unreachable_keeps_waiting(self):
        order, payment = self.place_online_order()
        with mock.patch("payments.paystack.verify", side_effect=paystack.PaystackError("down")), \
                self.assertLogs("payments.views", level="WARNING"):
            resp = self.client.get(reverse("payments:paystack_return"), {"reference": payment.reference})
        self.assertRedirects(resp, order.get_absolute_url())
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.INITIALIZED)

    def test_initiate_failure_shows_message(self):
        self.client.force_login(self.shopper)
        self.add(self.pa)
        with mock.patch("payments.paystack.initialize", side_effect=paystack.PaystackError("Merchant not active")):
            resp = self.checkout(method="online")
            resp = self.client.get(resp["Location"], follow=True)
        self.assertContains(resp, "Merchant not active")
        self.assertEqual(Payment.objects.get().status, Payment.Status.FAILED)

    def test_check_payments_command(self):
        order, payment = self.place_online_order()
        Payment.objects.filter(pk=payment.pk).update(created_at=timezone.now() - timedelta(minutes=20))
        with mock.patch("payments.paystack.verify", return_value=approved(payment)):
            call_command("check_payments", stdout=StringIO())
        order.refresh_from_db()
        self.assertTrue(order.is_paid)

        Payment.objects.filter(pk=payment.pk).update(status=Payment.Status.INITIALIZED,
                                                     created_at=timezone.now() - timedelta(days=3))
        with mock.patch("payments.paystack.verify") as status:
            call_command("check_payments", stdout=StringIO())
        status.assert_not_called()
        self.assertEqual(Payment.objects.get(pk=payment.pk).status, Payment.Status.ABANDONED)


    def test_wrong_currency_is_not_accepted(self):
        order, payment = self.place_online_order()
        self.come_back(payment, approved(payment, currency="NGN"))
        order.refresh_from_db()
        self.assertFalse(order.is_paid)

    def webhook(self, body, secret="sk_test_123"):
        raw = json.dumps(body).encode()
        sig = hmac.new(secret.encode(), raw, hashlib.sha512).hexdigest()
        return self.client.post(reverse("payments:paystack_webhook"), raw, content_type="application/json",
                                HTTP_X_PAYSTACK_SIGNATURE=sig)

    def test_webhook_confirms_with_paystack(self):
        order, payment = self.place_online_order()
        self.client.logout()
        event = {"event": "charge.success", "data": {"reference": payment.reference, "status": "success"}}
        with mock.patch("payments.paystack.verify", return_value=approved(payment)) as verify:
            self.assertEqual(self.webhook(event).status_code, 200)
        verify.assert_called_once_with(payment.reference)
        order.refresh_from_db()
        self.assertTrue(order.is_paid)

    def test_webhook_with_bad_signature_is_refused(self):
        order, payment = self.place_online_order()
        event = {"event": "charge.success", "data": {"reference": payment.reference}}
        with mock.patch("payments.paystack.verify") as verify:
            self.assertEqual(self.webhook(event, secret="wrong").status_code, 401)
            resp = self.client.post(reverse("payments:paystack_webhook"), json.dumps(event),
                                    content_type="application/json")
            self.assertEqual(resp.status_code, 401)
        verify.assert_not_called()
        order.refresh_from_db()
        self.assertFalse(order.is_paid)

    def test_webhook_says_paid_but_paystack_does_not(self):
        order, payment = self.place_online_order()
        event = {"event": "charge.success", "data": {"reference": payment.reference}}
        with mock.patch("payments.paystack.verify", return_value=reply(payment, "abandoned")):
            self.webhook(event)
        order.refresh_from_db()
        self.assertFalse(order.is_paid)


@override_settings(**PAYSTACK)
class PaystackClientTests(TestCase):
    def test_amount_and_reference(self):
        self.assertEqual(paystack.to_minor(Decimal("120.5")), 12050)
        self.assertEqual(paystack.to_minor(Decimal("1")), 100)
        with self.assertRaises(paystack.PaystackError):
            paystack.to_minor(Decimal("0"))
        self.assertNotEqual(paystack.new_reference(), paystack.new_reference())

    def test_interpret(self):
        ok = {"data": {"status": "success", "reference": "R1", "amount": 12050, "currency": "GHS", "channel": "card"}}
        result = paystack.interpret(ok, "R1")
        self.assertEqual((result["state"], result["amount"], result["channel"]),
                         (paystack.SUCCESS, Decimal("120.50"), "card"))
        self.assertEqual(paystack.interpret({"data": {"status": "failed", "reference": "R1"}}, "R1")["state"],
                         paystack.FAILED)
        self.assertEqual(paystack.interpret({"data": {"status": "abandoned", "reference": "R1"}}, "R1")["state"],
                         paystack.PENDING)
        self.assertEqual(paystack.interpret({}, "R1")["state"], paystack.PENDING)
        self.assertEqual(paystack.interpret(ok, "R2")["state"], paystack.PENDING)  # about another transaction
        self.assertIsNone(paystack.interpret({"data": {**ok["data"], "amount": "12050"}}, "R1")["amount"])

    def test_initialize_request(self):
        resp = mock.Mock(ok=True, status_code=200)
        resp.json.return_value = {"status": True, "data": {"authorization_url": CHECKOUT_URL, "reference": "R1"}}
        with mock.patch("payments.paystack.requests.post", return_value=resp) as post:
            url = paystack.initialize(reference="R1", amount=Decimal("65"), description="Parcel",
                                      email="a@x.com", callback_url="https://shop.test/payments/paystack/return/")
        self.assertEqual(url, CHECKOUT_URL)
        (address,), kwargs = post.call_args
        self.assertEqual(address, "https://api.paystack.co/transaction/initialize")
        self.assertEqual((kwargs["json"]["amount"], kwargs["json"]["currency"], kwargs["json"]["reference"]),
                         (6500, "GHS", "R1"))
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer sk_test_123")

    def test_initialize_refused(self):
        resp = mock.Mock(ok=False, status_code=401)
        resp.json.return_value = {"status": False, "message": "Invalid key"}
        with mock.patch("payments.paystack.requests.post", return_value=resp), \
                self.assertLogs("payments.paystack", level="WARNING"), \
                self.assertRaisesMessage(paystack.PaystackError, "Invalid key"):
            paystack.initialize(reference="R1", amount=Decimal("1"), description="x", email="a@x.com", callback_url="/")

    def test_verify_address(self):
        resp = mock.Mock(ok=True, status_code=200)
        resp.json.return_value = {"status": True, "data": {}}
        with mock.patch("payments.paystack.requests.get", return_value=resp) as get:
            paystack.verify("BM123")
        self.assertEqual(get.call_args.args[0], "https://api.paystack.co/transaction/verify/BM123")


@override_settings(ORDER_NOTIFICATION_EMAILS=["team@wanzam.com"], SITE_URL="https://shop.test")
class EmailNotificationTests(MarketplaceTestCase):
    def setUp(self):
        super().setUp()
        Store.objects.filter(pk=self.store_b.pk).update(email="orders@storeb.test")

    def place_cod_order(self):
        self.client.force_login(self.shopper)
        self.add(self.pa, 2)
        self.add(self.pb, 1)
        with self.captureOnCommitCallbacks(execute=True):
            self.checkout()
        return Order.objects.get()

    def mail_to(self, addr):
        return [m for m in mail.outbox if addr in m.to]

    def test_cod_order_emails_customer_each_vendor_and_team(self):
        order = self.place_cod_order()
        customer = self.mail_to("c@x.com")
        self.assertEqual(len(customer), 1)
        self.assertIn(order.number, customer[0].subject)
        self.assertIn("GH₵ 270.00", customer[0].body)
        self.assertIn(f"https://shop.test/orders/{order.number}/", customer[0].body)
        html = customer[0].alternatives[0][0]
        self.assertIn("Thank you for your order", html)

        # Each vendor hears only about their own items, at the store's own address if set.
        to_a, to_b = self.mail_to("a@x.com"), self.mail_to("orders@storeb.test")
        self.assertEqual((len(to_a), len(to_b)), (1, 1))
        self.assertIn("2 x Phone", to_a[0].body)
        self.assertNotIn("Speaker", to_a[0].body)
        self.assertIn("1 x Speaker", to_b[0].body)
        self.assertNotIn("x Phone", to_b[0].body)
        self.assertIn("GH₵ 180.00", to_a[0].body)  # 2 x 100 minus 10% commission

        self.assertEqual(len(self.mail_to("team@wanzam.com")), 1)
        self.assertEqual(len(mail.outbox), 4)

    def test_item_updates_email_the_customer(self):
        order = self.place_cod_order()
        mail.outbox.clear()
        item = order.items.get(store=self.store_b)
        self.client.force_login(self.vendor_b)
        url = reverse("stores:item_status", args=[item.pk])
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {"status": "processing"})  # internal step: no email
        self.assertEqual(len(mail.outbox), 0)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {"status": "shipped"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["c@x.com"])
        self.assertIn("on its way", mail.outbox[0].subject)

    def test_customer_cancel_emails_customer_and_vendors(self):
        order = self.place_cod_order()
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("orders:cancel", args=[order.number]))
        self.assertEqual(len(self.mail_to("c@x.com")), 1)
        vendor_mail = self.mail_to("a@x.com") + self.mail_to("orders@storeb.test")
        self.assertEqual(len(vendor_mail), 2)
        self.assertTrue(all("do not ship" in m.subject for m in vendor_mail))

    def test_failing_email_does_not_break_checkout(self):
        self.client.force_login(self.shopper)
        self.add(self.pa)
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("smtp down")), \
                self.assertLogs("orders.notifications", level="ERROR"), \
                self.captureOnCommitCallbacks(execute=True):
            resp = self.checkout()
        order = Order.objects.get()
        self.assertRedirects(resp, order.get_absolute_url())

    @override_settings(**PAYSTACK)
    def test_online_payment_emails_only_after_payment_and_only_once(self):
        self.client.force_login(self.shopper)
        self.add(self.pa)
        with mock.patch("payments.paystack.initialize", return_value=CHECKOUT_URL), \
                self.captureOnCommitCallbacks(execute=True):
            self.checkout(method="online")
            self.client.get(reverse("payments:pay_order", args=[Order.objects.get().number]))
        self.assertEqual(len(mail.outbox), 0)  # nobody is told about an unpaid online order

        payment = Payment.objects.get()
        for _ in range(2):  # e.g. the return page and the scheduled check both confirm it
            with mock.patch("payments.paystack.verify", return_value=approved(payment)), \
                    self.captureOnCommitCallbacks(execute=True):
                self.client.get(reverse("payments:paystack_return"), {"reference": payment.reference})
        customer = self.mail_to("c@x.com")
        self.assertEqual(len(customer), 1)
        self.assertIn("Payment received", customer[0].subject)
        self.assertEqual(len(self.mail_to("a@x.com")), 1)
        self.assertIn("(paid)", self.mail_to("a@x.com")[0].subject)


@override_settings(SITE_URL="https://shop.test")
class PasswordResetTests(MarketplaceTestCase):
    def request_reset(self, email):
        return self.client.post(reverse("accounts:password_reset"), {"email": email})

    def reset_link(self):
        import re

        body = mail.outbox[-1].body
        return re.search(r"https://shop\.test(/accounts/password/reset/[^/\s]+/[^/\s]+/)", body).group(1)

    def test_full_reset_flow(self):
        resp = self.request_reset("C@X.COM")  # case doesn't matter
        self.assertRedirects(resp, reverse("accounts:password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["c@x.com"])
        self.assertIn("reset your password", mail.outbox[0].subject)
        self.assertIn("https://shop.test/accounts/password/reset/", mail.outbox[0].alternatives[0][0])

        # Django swaps the token for a session value, then shows the form.
        resp = self.client.get(self.reset_link(), follow=True)
        self.assertTrue(resp.context["validlink"])
        resp = self.client.post(resp.redirect_chain[-1][0], {
            "new_password1": "brand-new-pass-77", "new_password2": "brand-new-pass-77",
        })
        self.assertRedirects(resp, reverse("accounts:password_reset_complete"))
        self.assertTrue(self.client.login(username="c@x.com", password="brand-new-pass-77"))

    def test_google_account_without_password_gets_reset_email(self):
        user = User.objects.get(email="c@x.com")
        user.set_unusable_password()
        user.save()
        self.request_reset("c@x.com")
        self.assertEqual(len(mail.outbox), 1)
        resp = self.client.get(self.reset_link(), follow=True)
        self.assertTrue(resp.context["validlink"])
        self.client.post(resp.redirect_chain[-1][0], {
            "new_password1": "brand-new-pass-77", "new_password2": "brand-new-pass-77",
        })
        self.assertTrue(self.client.login(username="c@x.com", password="brand-new-pass-77"))

    def test_inactive_account_gets_no_reset_email(self):
        User.objects.filter(email="c@x.com").update(is_active=False)
        self.request_reset("c@x.com")
        self.assertEqual(len(mail.outbox), 0)

    def test_link_cannot_be_reused(self):
        self.request_reset("c@x.com")
        link = self.reset_link()
        resp = self.client.get(link, follow=True)
        self.client.post(resp.redirect_chain[-1][0], {
            "new_password1": "brand-new-pass-77", "new_password2": "brand-new-pass-77",
        })
        self.client.logout()
        resp = self.client.get(link, follow=True)
        self.assertFalse(resp.context["validlink"])

    def test_unknown_email_looks_the_same_but_sends_nothing(self):
        resp = self.request_reset("nobody@x.com")
        self.assertRedirects(resp, reverse("accounts:password_reset_done"))
        self.assertEqual(len(mail.outbox), 0)

    def test_email_failure_is_logged_not_crashed(self):
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("smtp down")), \
                self.assertLogs("django.contrib.auth", level="ERROR"):
            resp = self.request_reset("c@x.com")
        self.assertRedirects(resp, reverse("accounts:password_reset_done"))

    def test_change_password_when_logged_in(self):
        self.client.force_login(self.shopper)
        resp = self.client.post(reverse("accounts:password_change"), {
            "old_password": "pw-12345!", "new_password1": "another-pass-88", "new_password2": "another-pass-88",
        })
        self.assertRedirects(resp, reverse("accounts:password_change_done"))
        self.shopper.refresh_from_db()
        self.assertTrue(self.shopper.check_password("another-pass-88"))

    def test_google_account_sets_password_without_old_one(self):
        self.shopper.set_unusable_password()
        self.shopper.save()
        self.client.force_login(self.shopper)
        page = self.client.get(reverse("accounts:password_change"))
        self.assertContains(page, "Set a password")
        self.assertNotContains(page, 'name="old_password"')
        resp = self.client.post(reverse("accounts:password_change"), {
            "new_password1": "another-pass-88", "new_password2": "another-pass-88",
        })
        self.assertRedirects(resp, reverse("accounts:password_change_done"))
        self.shopper.refresh_from_db()
        self.assertTrue(self.shopper.check_password("another-pass-88"))
        # Now it has a password, so changing it again asks for the old one.
        self.assertContains(self.client.get(reverse("accounts:password_change")), 'name="old_password"')

    def test_pages_render(self):
        for url in [reverse("accounts:password_reset"), reverse("accounts:password_reset_done"),
                    reverse("accounts:password_reset_complete")]:
            self.assertEqual(self.client.get(url).status_code, 200)
        self.assertContains(self.client.get(reverse("accounts:login")), reverse("accounts:password_reset"))


class RateLimitTests(MarketplaceTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()

    def login(self, email, password, url="accounts:login", **extra):
        return self.client.post(reverse(url), {"username": email, "password": password}, **extra)

    def test_account_locks_after_five_failures_even_with_right_password(self):
        for _ in range(5):
            self.assertEqual(self.login("c@x.com", "wrong").status_code, 200)
        resp = self.login("c@x.com", "pw-12345!")  # correct password, but locked
        self.assertEqual(resp.status_code, 429)
        self.assertContains(resp, "Too many failed sign-in attempts", status_code=429)
        self.assertNotIn("_auth_user_id", self.client.session)
        # Other accounts are unaffected.
        self.assertEqual(self.login("a@x.com", "pw-12345!").status_code, 302)

    def test_email_case_and_spaces_dont_bypass_the_limit(self):
        for email in ["c@x.com", "C@X.COM", " c@x.com", "c@X.com", "C@x.com"]:
            self.login(email, "wrong")
        self.assertEqual(self.login("c@x.com", "pw-12345!").status_code, 429)

    def test_successful_login_resets_the_account_counter(self):
        for _ in range(4):
            self.login("c@x.com", "wrong")
        self.assertEqual(self.login("c@x.com", "pw-12345!").status_code, 302)
        self.client.logout()
        for _ in range(4):
            self.login("c@x.com", "wrong")
        self.assertEqual(self.login("c@x.com", "pw-12345!").status_code, 302)

    def test_one_address_trying_many_accounts_is_blocked(self):
        for i in range(30):
            self.login(f"guess{i}@x.com", "wrong")
        self.assertEqual(self.login("c@x.com", "pw-12345!").status_code, 429)
        # A different address can still sign in.
        self.assertEqual(self.login("c@x.com", "pw-12345!", REMOTE_ADDR="10.0.0.9").status_code, 302)

    def test_admin_login_is_limited_too(self):
        User.objects.create_superuser("boss@x.com", "boss-pass-123!")
        for _ in range(5):
            self.login("boss@x.com", "wrong", url="admin:login")
        resp = self.login("boss@x.com", "boss-pass-123!", url="admin:login")
        self.assertContains(resp, "Too many failed sign-in attempts")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_reset_emails_capped_per_address_without_revealing_it(self):
        for _ in range(5):
            resp = self.client.post(reverse("accounts:password_reset"), {"email": "c@x.com"})
            self.assertRedirects(resp, reverse("accounts:password_reset_done"))
        self.assertEqual(len(mail.outbox), 3)

    def test_reset_requests_capped_per_ip(self):
        for i in range(10):
            self.client.post(reverse("accounts:password_reset"), {"email": f"n{i}@x.com"})
        resp = self.client.post(reverse("accounts:password_reset"), {"email": "c@x.com"})
        self.assertEqual(resp.status_code, 429)
        self.assertContains(resp, "Too many reset requests", status_code=429)
        self.assertEqual(len(mail.outbox), 0)


class PhoneNumberTests(TestCase):
    def test_normalize(self):
        cases = {
            "024 123 4567": "233241234567",
            "0241234567": "233241234567",
            "+233 24 123 4567": "233241234567",
            "00233241234567": "233241234567",
            "233241234567": "233241234567",
            "+1 (555) 010-1234": "15550101234",
            "024 123": None,          # too short for Ghana
            "+233 24 123 45678": None,  # too long for Ghana
            "call me": None,
            "": None,
        }
        for raw, expected in cases.items():
            self.assertEqual(sms.normalize_phone(raw), expected, raw)

    def test_plain_text_keeps_texts_cheap(self):
        self.assertEqual(sms.plain("Kente “Royal” – GH₵ 5 × 2 café"), 'Kente "Royal" - GHC 5 x 2 cafe')


@override_settings(ORDER_NOTIFICATION_PHONES=["0200000001"], SITE_URL="https://shop.test")
class SmsNotificationTests(MarketplaceTestCase):
    def setUp(self):
        super().setUp()
        Store.objects.filter(pk=self.store_b.pk).update(phone="0277000002")  # store's own number
        User.objects.filter(pk=self.vendor_a.pk).update(phone="+233 24 400 0001")  # store A: owner's number

    def place_cod_order(self):
        self.client.force_login(self.shopper)
        self.add(self.pa, 2)
        self.add(self.pb, 1)
        with self.captureOnCommitCallbacks(execute=True):
            self.checkout()
        return Order.objects.get()

    def texts_to(self, number):
        return [t["message"] for t in sms.outbox if t["to"] == number]

    def test_cod_order_texts_customer_each_vendor_and_team(self):
        order = self.place_cod_order()
        customer = self.texts_to("233240000000")
        self.assertEqual(len(customer), 1)
        self.assertIn(f"Order {order.number} confirmed", customer[0])
        self.assertIn("GHS 270.00", customer[0])
        self.assertIn(f"https://shop.test/orders/{order.number}/", customer[0])

        to_a, to_b = self.texts_to("233244000001"), self.texts_to("233277000002")
        self.assertEqual((len(to_a), len(to_b)), (1, 1))
        self.assertIn("2 x Phone", to_a[0])
        self.assertNotIn("Speaker", to_a[0])
        self.assertIn("You earn GHS 180.00", to_a[0])
        self.assertIn("1 x Speaker", to_b[0])
        self.assertIn("Cash on delivery", to_b[0])

        self.assertEqual(len(self.texts_to("233200000001")), 1)
        self.assertEqual(len(sms.outbox), 4)
        self.assertTrue(all(t["message"].startswith("Wanzam: ") for t in sms.outbox))

    def test_vendor_without_any_phone_is_skipped(self):
        User.objects.filter(pk=self.vendor_a.pk).update(phone="")
        self.place_cod_order()
        self.assertEqual(len(sms.outbox), 3)

    def test_shipping_and_delivery_text_the_customer(self):
        order = self.place_cod_order()
        sms.outbox.clear()
        item = order.items.get(store=self.store_b)
        self.client.force_login(self.vendor_b)
        url = reverse("stores:item_status", args=[item.pk])
        for status in ["processing", "shipped", "delivered"]:
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(url, {"status": status})
        texts = self.texts_to("233240000000")
        self.assertEqual(len(texts), 2)  # processing is internal: no text
        self.assertIn("Speaker", texts[0])
        self.assertIn("on its way", texts[0])
        self.assertIn("cash ready", texts[0])
        self.assertIn("was delivered", texts[1])

    def test_cancelling_texts_customer_and_vendors(self):
        order = self.place_cod_order()
        sms.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("orders:cancel", args=[order.number]))
        self.assertIn("cancelled as you asked", self.texts_to("233240000000")[0])
        self.assertIn("Do not ship: 2 x Phone", self.texts_to("233244000001")[0])
        self.assertIn("Do not ship: 1 x Speaker", self.texts_to("233277000002")[0])

    def test_checkout_rejects_a_phone_we_cannot_text(self):
        self.client.force_login(self.shopper)
        self.add(self.pa)
        resp = self.client.post(reverse("orders:checkout"), {
            "full_name": "Ama", "email": "c@x.com", "phone": "12345",
            "address": "1 Main St", "city": "Accra", "payment_method": "cod",
        })
        self.assertContains(resp, "Enter a valid phone number")
        self.assertFalse(Order.objects.exists())

    @override_settings(SMS_BACKEND="disabled")
    def test_disabled_sends_no_texts(self):
        self.place_cod_order()
        self.assertEqual(sms.outbox, [])
        self.assertEqual(len(mail.outbox), 3)  # emails still go (customer + 2 vendors)

    @override_settings(SMS_BACKEND="arkesel", ARKESEL_API_KEY="ark-key", SMS_SENDER_ID="Wanzam")
    def test_arkesel_request(self):
        ok = mock.Mock(status_code=200, text="", **{"json.return_value": {"status": "success"}})
        with mock.patch("core.sms.requests.post", return_value=ok) as post:
            self.assertTrue(sms.send("024 123 4567", "Hello"))
        url = post.call_args.args[0]
        self.assertEqual(url, "https://sms.arkesel.com/api/v2/sms/send")
        self.assertEqual(post.call_args.kwargs["headers"], {"api-key": "ark-key"})
        self.assertEqual(post.call_args.kwargs["json"],
                         {"sender": "Wanzam", "message": "Hello", "recipients": ["233241234567"]})

    @override_settings(SMS_BACKEND="letsfish", LETSFISH_APP_ID="app1", LETSFISH_APP_SECRET="sec", SMS_SENDER_ID="Wanzam")
    def test_letsfish_request(self):
        accepted = {"success": True, "status": 202, "message": "Request accepted for processing",
                    "data": [{"recipient": "233241234567", "reference": "sms_1", "status": "queued"}]}
        ok = mock.Mock(status_code=202, text="", **{"json.return_value": accepted})
        with mock.patch("core.sms.requests.post", return_value=ok) as post:
            self.assertTrue(sms.send("024 123 4567", "Hello"))
        self.assertEqual(post.call_args.args[0], "https://api.letsfish.africa/v1/sms")
        self.assertEqual(post.call_args.kwargs["headers"], {"Authorization": "Bearer app1.sec"})
        self.assertEqual(post.call_args.kwargs["json"],
                         {"sender_id": "Wanzam", "message": "Hello", "recipients": ["233241234567"]})

    @override_settings(SMS_BACKEND="letsfish", LETSFISH_APP_ID="app1", LETSFISH_APP_SECRET="sec")
    def test_letsfish_rejections(self):
        error = {"success": False, "error": {"status": 402, "title": "Insufficient balance"}}
        no_route = {"success": True, "status": 202, "data": [{"recipient": "233241234567", "status": "no-route-found"}]}
        for resp in [mock.Mock(status_code=402, text="low balance", **{"json.return_value": error}),
                     mock.Mock(status_code=202, text="", **{"json.return_value": no_route})]:
            with self.subTest(status=resp.status_code), mock.patch("core.sms.requests.post", return_value=resp),                     self.assertLogs("core.sms", level="ERROR"):
                self.assertFalse(sms.send("0241234567", "Hi"))
        with override_settings(LETSFISH_APP_SECRET=""), self.assertLogs("core.sms", level="ERROR"),                 mock.patch("core.sms.requests.post") as post:
            self.assertFalse(sms.send("0241234567", "Hi"))
        post.assert_not_called()

    @override_settings(SMS_BACKEND="twilio", TWILIO_ACCOUNT_SID="AC1", TWILIO_AUTH_TOKEN="tok", TWILIO_FROM="+15550000000")
    def test_twilio_request(self):
        with mock.patch("core.sms.requests.post", return_value=mock.Mock(status_code=201)) as post:
            self.assertTrue(sms.send("024 123 4567", "Hello"))
        self.assertEqual(post.call_args.args[0], "https://api.twilio.com/2010-04-01/Accounts/AC1/Messages.json")
        self.assertEqual(post.call_args.kwargs["auth"], ("AC1", "tok"))
        self.assertEqual(post.call_args.kwargs["data"], {"To": "+233241234567", "From": "+15550000000", "Body": "Hello"})

    @override_settings(SMS_BACKEND="arkesel", ARKESEL_API_KEY="ark-key")
    def test_provider_failure_does_not_break_checkout(self):
        self.client.force_login(self.shopper)
        self.add(self.pa)
        rejected = mock.Mock(status_code=200, text='{"status":"error"}', **{"json.return_value": {"status": "error"}})
        with mock.patch("core.sms.requests.post", return_value=rejected), \
                self.assertLogs("core.sms", level="ERROR"), \
                self.captureOnCommitCallbacks(execute=True):
            resp = self.checkout()
        self.assertRedirects(resp, Order.objects.get().get_absolute_url())
        self.assertEqual(len(mail.outbox), 2)  # customer + vendor emails still sent

        with mock.patch("core.sms.requests.post", side_effect=requests.ConnectionError("down")), \
                self.assertLogs("core.sms", level="ERROR"):
            self.assertFalse(sms.send("0241234567", "Hi"))


class PageSmokeTests(MarketplaceTestCase):
    def test_public_pages_render(self):
        for url in [
            reverse("core:home"), reverse("catalog:product_list") + "?q=pho&sort=price_desc&min=1&on_sale=1",
            reverse("catalog:category", args=[self.cat.slug]), self.pa.get_absolute_url(),
            reverse("catalog:store_list"), self.store_a.get_absolute_url(), reverse("cart:detail"),
            reverse("accounts:login"), reverse("accounts:signup"), reverse("core:sell"),
        ]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_vendor_pages_render(self):
        self.client.force_login(self.vendor_a)
        for name in ["stores:dashboard", "stores:product_list", "stores:product_create", "stores:order_list", "stores:settings"]:
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_signup_and_apply_for_store(self):
        resp = self.client.post(reverse("accounts:signup"), {
            "first_name": "Kofi", "last_name": "B", "email": "kofi@x.com", "phone": "",
            "password1": "a-strong-pass-123", "password2": "a-strong-pass-123",
        })
        self.assertEqual(resp.status_code, 302)
        resp = self.client.post(reverse("stores:apply"), {"name": "Kofi Shop", "city": "Ho"})
        self.assertRedirects(resp, reverse("stores:pending"))
        self.assertEqual(Store.objects.get(name="Kofi Shop").status, Store.Status.PENDING)


class FlashSaleTests(MarketplaceTestCase):
    def setUp(self):
        super().setUp()
        from datetime import timedelta

        from django.utils import timezone

        from catalog.models import FlashSale
        self.FlashSale, self.now, self.td = FlashSale, timezone.now(), timedelta
        self.sale = FlashSale.objects.create(  # Speaker: normally 50, stock 10
            product=self.pb, sale_price=Decimal("35.00"), starts_at=self.now - timedelta(hours=1),
            ends_at=self.now + timedelta(hours=5), quantity=4,
        )
        self.client.force_login(self.shopper)

    def place(self, qty, **post):
        self.add(self.pb, qty)
        data = {"full_name": "Ama Mensah", "email": "c@x.com", "phone": "0240000000",
                "address": "1 Main St", "city": "Accra", "region": "Greater Accra", "payment_method": "cod", **post}
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("orders:checkout"), data)

    def test_flash_price_is_shown_and_charged(self):
        home = self.client.get(reverse("core:home"))
        self.assertContains(home, "Flash sale")
        self.assertContains(home, "-30%")
        self.assertContains(home, "Only 4 left!")  # 5 or fewer left: urgent wording
        page = self.client.get(self.pb.get_absolute_url())
        self.assertContains(page, "GH₵ 35.00")
        self.assertContains(page, "only 4 left at this price")
        self.assertContains(page, '<span class="sx-save">-30%</span>', html=False)  # same discount as the card, against the normal price

        self.place(2, expected_subtotal="70.00")
        item = OrderItem.objects.get()
        self.assertEqual((item.unit_price, item.line_total, item.flash_sale), (Decimal("35.00"), Decimal("70.00"), self.sale))
        self.assertEqual(Order.objects.get().total, Decimal("90.00"))  # + 20 delivery
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.sold, 2)

    def test_more_than_the_flash_units_left_pays_the_normal_price(self):
        self.add(self.pb, 5)
        cart = self.client.get(reverse("cart:detail"))
        self.assertContains(cart, "Only 4 left at the flash price")
        self.place(0)  # already in cart
        item = OrderItem.objects.get()
        self.assertEqual((item.unit_price, item.flash_sale), (Decimal("50.00"), None))
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.sold, 0)

    def test_sale_not_running_means_normal_price(self):
        cases = [
            dict(starts_at=self.now + self.td(hours=1), ends_at=self.now + self.td(hours=2)),  # not started
            dict(ends_at=self.now - self.td(minutes=1), starts_at=self.now - self.td(hours=2)),  # ended
            dict(is_active=False),  # switched off
            dict(sold=4),  # sold out
        ]
        for change in cases:
            self.FlashSale.objects.filter(pk=self.sale.pk).update(
                starts_at=self.now - self.td(hours=1), ends_at=self.now + self.td(hours=5), is_active=True, sold=0
            )
            self.FlashSale.objects.filter(pk=self.sale.pk).update(**change)
            product = Product.objects.get(pk=self.pb.pk)
            self.assertIsNone(product.flash_sale, change)
            self.assertEqual(product.current_price, Decimal("50.00"), change)

    def test_price_change_during_checkout_charges_nothing(self):
        self.add(self.pb, 1)
        self.client.get(reverse("orders:checkout"))  # customer sees 35.00
        self.FlashSale.objects.filter(pk=self.sale.pk).update(ends_at=self.now)  # sale ends meanwhile
        resp = self.place(0, expected_subtotal="35.00")
        self.assertEqual(resp["Location"], reverse("cart:detail"))
        self.assertFalse(Order.objects.exists())
        self.assertContains(self.client.get(reverse("cart:detail")), "prices changed")

    def test_checkout_page_carries_the_shown_subtotal(self):
        self.add(self.pb, 2)
        self.assertContains(self.client.get(reverse("orders:checkout")), 'name="expected_subtotal" value="70.00"')

    def test_cancelling_gives_flash_units_back(self):
        self.place(3)
        order = Order.objects.get()
        self.client.post(reverse("orders:cancel", args=[order.number]))
        self.sale.refresh_from_db()
        self.pb.refresh_from_db()
        self.assertEqual((self.sale.sold, self.pb.stock), (0, 10))

    def test_validation(self):
        from django.core.exceptions import ValidationError
        too_high = self.FlashSale(product=self.pb, sale_price=Decimal("50.00"), starts_at=self.now + self.td(days=1),
                                  ends_at=self.now + self.td(days=2), quantity=1)
        with self.assertRaisesMessage(ValidationError, "lower than the normal price"):
            too_high.full_clean()
        overlap = self.FlashSale(product=self.pb, sale_price=Decimal("30.00"), starts_at=self.now,
                                 ends_at=self.now + self.td(days=1), quantity=1)
        with self.assertRaisesMessage(ValidationError, "already has a flash sale"):
            overlap.full_clean()

    def test_listing_filters(self):
        flash = self.client.get(reverse("catalog:product_list"), {"flash": 1})
        self.assertEqual([p.pk for p in flash.context["page"]], [self.pb.pk])
        on_sale = self.client.get(reverse("catalog:product_list"), {"on_sale": 1})
        self.assertIn(self.pb.pk, [p.pk for p in on_sale.context["page"]])

    def test_upcoming_sale_shows_a_starts_in_card(self):
        self.FlashSale.objects.filter(pk=self.sale.pk).update(
            starts_at=self.now + self.td(hours=3), ends_at=self.now + self.td(hours=6)
        )
        home = self.client.get(reverse("core:home"))
        self.assertContains(home, "Starts in")
        self.assertNotContains(home, "-30%")


class BannerSliderTests(TestCase):
    def setUp(self):
        from datetime import timedelta

        from django.utils import timezone

        from core.models import Banner
        self.Banner, self.now, self.td = Banner, timezone.now(), timedelta

    def make(self, title, **kw):
        return self.Banner.objects.create(title=title, **kw)

    def test_without_banners_the_classic_hero_shows(self):
        home = self.client.get(reverse("core:home"))
        self.assertContains(home, "Everything you need, from sellers you can trust.")
        self.assertNotContains(home, "data-slider")

    def test_slider_shows_live_banners_in_order(self):
        self.make("Second", sort_order=20, button_text="Shop", button_url="/shop/")
        self.make("First", sort_order=10)
        self.make("Switched off", is_active=False)
        self.make("Not yet", starts_at=self.now + self.td(days=1))
        self.make("Expired", ends_at=self.now - self.td(minutes=1))
        self.make("Scheduled now", sort_order=30, starts_at=self.now - self.td(days=1), ends_at=self.now + self.td(days=1))
        home = self.client.get(reverse("core:home"))
        self.assertEqual([b.title for b in home.context["banners"]], ["First", "Second", "Scheduled now"])
        html = home.content.decode()
        self.assertIn("<h1>First</h1>", html)  # only the first slide is the page heading
        self.assertIn("<h2>Second</h2>", html)
        self.assertIn('aria-label="Go to slide 3: Scheduled now"', html)
        self.assertIn("js/slider.js", html)
        self.assertIn('href="/shop/">Shop</a>', html)
        for hidden in ["Switched off", "Not yet", "Expired"]:
            self.assertNotIn(hidden, html)

    def test_single_banner_has_no_controls(self):
        self.make("Only one")
        home = self.client.get(reverse("core:home"))
        self.assertContains(home, "<h1>Only one</h1>")
        self.assertNotContains(home, "slider-dot")
        self.assertNotContains(home, "js/slider.js")

    def test_links_must_be_safe(self):
        from django.core.exceptions import ValidationError

        from core.models import validate_link
        for ok in ["/shop/", "/shop/?flash=1", "https://example.com/x", ""]:
            validate_link(ok)
        for bad in ["javascript:alert(1)", "//evil.example", "data:text/html,hi", "shop"]:
            with self.assertRaises(ValidationError, msg=bad):
                validate_link(bad)

    def test_validation(self):
        from django.core.exceptions import ValidationError
        cases = [
            (dict(button_text="Go"), "button_url"),
            (dict(starts_at=self.now, ends_at=self.now - self.td(hours=1)), "ends_at"),
            (dict(show_text=False), "image"),
        ]
        for fields, error_field in cases:
            with self.assertRaises(ValidationError) as ctx:
                self.Banner(title="X", **fields).full_clean()
            self.assertIn(error_field, ctx.exception.message_dict, fields)

    def test_admin_pages(self):
        admin_user = User.objects.create_superuser("boss@x.com", "boss-pass-123!")
        self.client.force_login(admin_user)
        self.make("In admin")
        for url in [reverse("admin:core_banner_changelist"), reverse("admin:core_banner_add")]:
            self.assertEqual(self.client.get(url).status_code, 200, url)


@override_settings(SMS_BACKEND="locmem")
class SiteSettingsTests(TestCase):
    def setUp(self):
        from core.models import ContactPhone, SiteSettings
        self.SiteSettings, self.ContactPhone = SiteSettings, ContactPhone
        self.site = SiteSettings.load()[0]
        sms.outbox.clear()

    def edit(self, **fields):
        for name, value in fields.items():
            setattr(self.site, name, value)
        self.site.save()

    def test_defaults_show_name_and_rights_line_without_credit(self):
        page = self.client.get(reverse("core:home"))
        self.assertContains(page, f"© {timezone.now().year} Wanzam. All rights reserved.")
        self.assertNotContains(page, "Designed by")
        self.assertNotContains(page, "data-ticker")  # no phone numbers yet

    def test_editing_settings_updates_every_page_and_texts(self):
        self.edit(site_name="Kente Mart", copyright_text="Some rights reserved.", tagline="Made in Kumasi.",
                  designed_by="Studio Ama", designed_by_url="https://studio.example")
        page = self.client.get(reverse("core:home"))
        self.assertContains(page, "Kente Mart")
        self.assertContains(page, "Some rights reserved.")
        self.assertContains(page, "Made in Kumasi.")
        self.assertContains(page, '<a href="https://studio.example" target="_blank" rel="noopener">Studio Ama</a>', html=True)
        self.assertContains(self.client.get(reverse("accounts:login")), "Kente Mart")
        sms.send("0241234567", f"{self.SiteSettings.name()}: hello")
        self.assertEqual(sms.outbox[-1]["message"], "Kente Mart: hello")

    def test_old_settings_cached_during_save_are_cleared_after_commit(self):
        from django.core.cache import cache
        old = {"settings": self.SiteSettings.objects.get(pk=1), "phones": []}
        with self.captureOnCommitCallbacks(execute=True):
            self.edit(site_name="Kente Mart")
            # Another server process loads a page before the save is committed and caches the old settings.
            cache.set(self.SiteSettings.CACHE_KEY, old)
        self.assertEqual(self.SiteSettings.name(), "Kente Mart")

    def test_credit_without_link_is_plain_text(self):
        self.edit(designed_by="Studio Ama")
        page = self.client.get(reverse("core:home"))
        self.assertContains(page, "Designed by Studio Ama")
        self.assertNotContains(page, 'rel="noopener">Studio Ama')

    def test_phone_numbers_rotate_in_top_bar_and_fill_contact_page(self):
        self.ContactPhone.objects.create(settings=self.site, label="Customer care", number="024 123 4567", is_whatsapp=True, sort_order=1)
        self.ContactPhone.objects.create(settings=self.site, label="Sellers", number="020 765 4321", sort_order=2)
        self.ContactPhone.objects.create(settings=self.site, label="Old line", number="055 000 0000", is_active=False)
        home = self.client.get(reverse("core:home"))
        self.assertContains(home, "data-ticker")
        self.assertContains(home, 'href="tel:+233241234567"')
        self.assertNotContains(home, "Old line")
        contact = self.client.get(reverse("core:contact"))
        self.assertContains(contact, "data-carousel")
        self.assertContains(contact, "020 765 4321")
        self.assertContains(contact, "https://wa.me/233241234567")
        self.assertNotContains(contact, "https://wa.me/233207654321")  # not on WhatsApp
        self.assertNotContains(contact, "Old line")

    def test_bad_values_are_rejected(self):
        from django.core.exceptions import ValidationError
        self.site.designed_by_url = "javascript:alert(1)"
        with self.assertRaises(ValidationError):
            self.site.full_clean()
        phone = self.ContactPhone(settings=self.site, label="Bad", number="12")
        with self.assertRaises(ValidationError):
            phone.full_clean()

    def test_only_one_settings_row_and_admin_opens_it(self):
        self.SiteSettings(site_name="Second").save()
        self.assertEqual(self.SiteSettings.objects.count(), 1)
        self.site.delete()
        self.assertEqual(self.SiteSettings.objects.count(), 1)
        self.client.force_login(User.objects.create_superuser("boss@x.com", "boss-pass-123!"))
        response = self.client.get(reverse("admin:core_sitesettings_changelist"))
        self.assertRedirects(response, reverse("admin:core_sitesettings_change", args=[1]))
        self.assertEqual(self.client.get(response["Location"]).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:core_sitesettings_add")).status_code, 403)


class BackgroundTaskTests(MarketplaceTestCase):
    """Emails and texts go through core.tasks.run_later."""

    @override_settings(BACKGROUND_TASKS=True)
    def test_queued_when_background_tasks_are_on(self):
        self.client.force_login(self.shopper)
        self.add(self.pa)
        with mock.patch("django_q.tasks.async_task") as queue, self.captureOnCommitCallbacks(execute=True):
            self.checkout()
        order = Order.objects.get()
        queue.assert_called_once()
        self.assertEqual(queue.call_args.args, ("orders.notifications._send_confirmation", order.pk, False))
        self.assertEqual(len(mail.outbox), 0)  # the worker sends it, not the request

        # The queued task does the sending when the worker runs it.
        from django.utils.module_loading import import_string
        import_string(queue.call_args.args[0])(*queue.call_args.args[1:])
        self.assertEqual(len(mail.outbox), 2)  # customer + vendor

    @override_settings(BACKGROUND_TASKS=True)
    def test_sent_straight_away_if_the_queue_is_down(self):
        self.client.force_login(self.shopper)
        self.add(self.pa)
        with mock.patch("django_q.tasks.async_task", side_effect=RuntimeError("db locked")), \
                self.assertLogs("core.tasks", level="ERROR"), self.captureOnCommitCallbacks(execute=True):
            self.checkout()
        self.assertEqual(len(mail.outbox), 2)

    def test_a_failing_task_does_not_break_the_request(self):
        self.client.force_login(self.shopper)
        self.add(self.pa)
        with mock.patch("orders.notifications._items_by_store", side_effect=RuntimeError("boom")), \
                self.assertLogs("core.tasks", level="ERROR"), self.captureOnCommitCallbacks(execute=True):
            resp = self.checkout()
        self.assertRedirects(resp, Order.objects.get().get_absolute_url())


class CsrfFailureTests(TestCase):
    """An out-of-date form token sends the shopper back with a message, not a bare 403 page."""

    def setUp(self):
        from django.test import Client
        self.client = Client(enforce_csrf_checks=True)

    def test_stale_token_goes_back_to_the_page(self):
        cart = reverse("cart:detail")
        self.client.get(cart)
        with self.assertLogs("core.views", "WARNING"):
            resp = self.client.post(reverse("cart:update", args=["x"]), {"quantity": 1, "csrfmiddlewaretoken": "stale"},
                                    HTTP_REFERER="http://testserver" + cart)
        self.assertRedirects(resp, "http://testserver" + cart, fetch_redirect_response=False)
        page = self.client.get(cart)
        self.assertContains(page, "That page had expired")

    def test_foreign_referer_goes_home(self):
        with self.assertLogs("core.views", "WARNING"):
            resp = self.client.post(reverse("cart:update", args=["x"]), {"quantity": 1},
                                    HTTP_REFERER="https://evil.example/")
        self.assertRedirects(resp, "/", fetch_redirect_response=False)


class ErrorPageTests(TestCase):
    """Errors show a branded page that says what happened and what to do next."""

    def test_missing_page(self):
        resp = self.client.get("/no-such-page/")
        self.assertEqual(resp.status_code, 404)
        self.assertContains(resp, "We couldn't find that page", status_code=404)
        self.assertContains(resp, 'action="%s"' % reverse("catalog:product_list"), status_code=404)

    def test_server_error_page(self):
        from django.test import RequestFactory
        from core.views import server_error
        resp = server_error(RequestFactory().get("/"))
        self.assertEqual(resp.status_code, 500)
        self.assertIn("something went wrong on our side", resp.content.decode())
        self.assertIn(reverse("orders:list"), resp.content.decode())

    def test_server_error_page_without_database(self):
        from django.test import RequestFactory
        from core.views import server_error
        with mock.patch("core.views.SiteSettings.load", side_effect=RuntimeError("db down")):
            resp = server_error(RequestFactory().get("/"))
        self.assertEqual(resp.status_code, 500)
        self.assertIn("something went wrong on our side", resp.content.decode())


class HelpTests(TestCase):
    """The Help Center page and the header's Help menu."""

    def test_help_center_lists_the_starter_topics(self):
        page = self.client.get(reverse("core:help"))
        for slug in ["place-an-order", "pay-for-your-order", "delivery-and-tracking", "cancel-an-order", "returns-and-refunds"]:
            self.assertContains(page, f'id="{slug}"')
        self.assertContains(page, "<ol><li>Open My orders and choose the order.</li>", html=False)

    def test_header_menu_follows_the_admin(self):
        from core.models import HelpTopic
        cache.clear()
        with self.captureOnCommitCallbacks(execute=True):
            HelpTopic.objects.filter(slug="returns-and-refunds").update(is_active=False)
            HelpTopic.objects.create(title="Gift cards", slug="gift-cards", body="Soon.")
        page = self.client.get(reverse("core:home"))
        self.assertContains(page, 'href="/help/#gift-cards"')
        self.assertNotContains(page, 'href="/help/#returns-and-refunds"')

    def test_help_text_is_escaped(self):
        from core.templatetags.helptext import help_body
        self.assertEqual(help_body("Hi <b>\n\n1. One\n2. Two"), "<p>Hi &lt;b&gt;</p><ol><li>One</li><li>Two</li></ol>")


class StaticVersionTests(TestCase):
    """Stylesheets and scripts carry a version, so browsers don't keep a week-old copy after an update."""

    def test_css_and_js_links_are_versioned(self):
        page = self.client.get(reverse("core:home")).content.decode()
        self.assertRegex(page, r'/static/css/storefront\.css\?v=[0-9a-f]{10}"')
        self.assertRegex(page, r'/static/js/catmenu\.js\?v=[0-9a-f]{10}"')


class ChristmasThemeTests(TestCase):
    """The Christmas look turns itself on in December and off after 6 January, unless the admin overrides it."""

    def look(self, theme, day):
        from datetime import date
        from core.models import SiteSettings
        site, _ = SiteSettings.objects.get_or_create(pk=1)
        site.seasonal_theme = theme
        site.save()
        cache.clear()
        with mock.patch("django.utils.timezone.localdate", return_value=date(*day)):
            return "christmas.css" in self.client.get(reverse("core:home")).content.decode()

    def test_automatic_follows_the_calendar(self):
        self.assertTrue(self.look("auto", (2026, 12, 1)))
        self.assertTrue(self.look("auto", (2027, 1, 6)))
        self.assertFalse(self.look("auto", (2027, 1, 7)))
        self.assertFalse(self.look("auto", (2026, 11, 30)))

    def test_admin_can_force_it(self):
        self.assertTrue(self.look("christmas", (2027, 3, 1)))
        self.assertFalse(self.look("off", (2026, 12, 25)))


class IdleTimeoutTests(TestCase):
    """Signed-in people are signed out after 10 minutes without activity; the page warns them at 8."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("idle@x.com", "pw-12345!", first_name="Idle")
        self.client.force_login(self.user)

    def wait(self, seconds):
        from core.middleware import LAST_ACTIVITY_KEY
        session = self.client.session
        session[LAST_ACTIVITY_KEY] -= seconds
        session.save()

    def test_page_carries_the_timer_settings(self):
        page = self.client.get(reverse("accounts:profile")).content.decode()
        self.assertIn('data-warn="480"', page)
        self.assertIn('data-logout="600"', page)
        self.assertIn("idle-timeout.js", page)

    def test_signed_out_after_ten_minutes_idle(self):
        self.client.get(reverse("core:home"))
        self.wait(11 * 60)
        response = self.client.get(reverse("accounts:profile"))
        self.assertRedirects(response, reverse("accounts:login") + "?next=" + reverse("accounts:profile"),
                             fetch_redirect_response=False)
        page = self.client.get(response.url).content.decode()
        self.assertIn("signed out after 10 minutes without activity", page)

    def test_activity_keeps_the_session(self):
        self.client.get(reverse("core:home"))
        self.wait(9 * 60)
        self.assertEqual(self.client.post(reverse("accounts:session_ping")).json(), {"ok": True})
        self.wait(9 * 60)  # 18 minutes since signing in, but only 9 since the ping
        self.assertEqual(self.client.get(reverse("accounts:profile")).status_code, 200)

    def test_background_requests_dont_count_as_activity(self):
        self.client.get(reverse("core:home"))
        self.wait(5 * 60)
        self.client.get(reverse("core:home"), headers={"X-Background": "1"})
        self.wait(6 * 60)
        self.assertEqual(self.client.get(reverse("accounts:profile")).status_code, 302)

    def test_ping_after_timeout_says_signed_out(self):
        self.client.get(reverse("core:home"))
        self.wait(11 * 60)
        self.assertEqual(self.client.post(reverse("accounts:session_ping")).status_code, 401)

    def test_idle_logout_endpoint(self):
        self.assertEqual(self.client.post(reverse("accounts:idle_logout")).status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(self.client.get(reverse("accounts:idle_logout")).status_code, 405)

    def test_anonymous_pages_have_no_timer(self):
        self.client.logout()
        self.assertNotIn("idle-timeout.js", self.client.get(reverse("core:home")).content.decode())


class PopupTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_cookie_notice_until_accepted(self):
        self.assertIn('id="cookie-notice"', self.client.get(reverse("core:home")).content.decode())
        self.client.cookies["wz_cookies_ok"] = "1"
        self.assertNotIn('id="cookie-notice"', self.client.get(reverse("core:home")).content.decode())

    def test_welcome_popup_once_and_switchable(self):
        from core.models import SiteSettings
        self.assertIn('id="welcome-popup"', self.client.get(reverse("core:home")).content.decode())
        self.client.cookies["wz_welcome"] = "1"
        self.assertNotIn('id="welcome-popup"', self.client.get(reverse("core:home")).content.decode())
        del self.client.cookies["wz_welcome"]
        site, _ = SiteSettings.objects.get_or_create(pk=1)
        site.welcome_popup = False
        site.save()
        cache.clear()
        self.assertNotIn('id="welcome-popup"', self.client.get(reverse("core:home")).content.decode())

    def test_subscribe_and_unsubscribe(self):
        from core.models import NewsletterSubscriber
        url = reverse("core:newsletter_subscribe")
        json = {"headers": {"Accept": "application/json"}}
        bad = self.client.post(url, {"email": "ama@example.com"}, **json)
        self.assertEqual(bad.status_code, 400)
        self.assertIn("Tick the box", bad.json()["error"])
        ok = self.client.post(url, {"email": " Ama@Example.com ", "consent": "1"}, **json)
        self.assertTrue(ok.json()["ok"])
        self.assertEqual(ok.cookies["wz_welcome"].value, "1")
        sub = NewsletterSubscriber.objects.get()
        self.assertEqual(sub.email, "ama@example.com")

        unsub = reverse("core:newsletter_unsubscribe", args=[sub.token])
        self.client.get(unsub)
        sub.refresh_from_db()
        self.assertTrue(sub.is_active)  # opening the link alone changes nothing
        self.client.post(unsub)
        sub.refresh_from_db()
        self.assertFalse(sub.is_active)

        self.client.post(url, {"email": "ama@example.com", "consent": "1"}, **json)
        sub.refresh_from_db()
        self.assertTrue(sub.is_active)
        self.assertEqual(NewsletterSubscriber.objects.count(), 1)

    def test_subscribe_without_javascript_redirects_back(self):
        response = self.client.post(reverse("core:newsletter_subscribe"), {"email": "kofi@example.com", "consent": "1"})
        self.assertRedirects(response, "/", fetch_redirect_response=False)


class PrivacyPageTests(TestCase):
    def test_page_and_links(self):
        page = self.client.get(reverse("core:privacy")).content.decode()
        self.assertIn("Privacy Policy", page)
        self.assertIn("Data Protection Act, 2012 (Act 843)", page)
        self.assertIn("after 10 minutes without activity", page)
        self.assertIn("Data Protection Commission", page)
        self.assertNotIn("registered with the Data Protection Commission of Ghana under number", page)
        home = self.client.get(reverse("core:home")).content.decode()
        self.assertIn(reverse("core:privacy") + "#cookies", home)  # from the cookie notice
        self.assertIn('href="' + reverse("core:privacy") + '"', home)  # footer


    def test_dpc_registration_number_shown_when_set(self):
        from core.models import SiteSettings
        site, _ = SiteSettings.objects.get_or_create(pk=1)
        site.dpc_registration = "DPC-12345"
        site.save()
        cache.clear()
        self.assertContains(self.client.get(reverse("core:privacy")), "DPC-12345")


class LiveChatTests(TestCase):
    """The tawk.to chat shows for customers only during chat hours (Ghana time)."""
    LINK = "https://tawk.to/chat/64f1a2b3c4d5e6f7a8b9c0d1/1h9abcdef"

    def setUp(self):
        from core.models import SiteSettings
        self.site, _ = SiteSettings.objects.get_or_create(pk=1)
        self.site.live_chat_link = self.LINK
        self.site.save()
        cache.clear()

    def page_at(self, *when, path="/"):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        at = datetime(*when, tzinfo=ZoneInfo("Africa/Accra"))
        with mock.patch("django.utils.timezone.now", return_value=at):
            return self.client.get(path).content.decode()

    def test_shown_during_hours_only(self):
        src = "https://embed.tawk.to/64f1a2b3c4d5e6f7a8b9c0d1/1h9abcdef"
        self.assertIn(src, self.page_at(2026, 12, 14, 10, 0))   # Monday 10:00
        self.assertIn(src, self.page_at(2026, 12, 19, 17, 59))  # Saturday 17:59
        self.assertNotIn(src, self.page_at(2026, 12, 14, 18, 0))  # closed at 18:00
        self.assertNotIn(src, self.page_at(2026, 12, 14, 7, 59))
        self.assertNotIn(src, self.page_at(2026, 12, 20, 12, 0))  # Sunday

    def test_closes_on_time_while_page_is_open(self):
        page = self.page_at(2026, 12, 14, 17, 30)
        self.assertIn("}, 1800000);", page)  # hidden after 30 minutes

    def test_contact_page_and_help_menu(self):
        self.assertIn("Live chat · online now", self.page_at(2026, 12, 14, 10, 0, path=reverse("core:contact")))
        closed = self.page_at(2026, 12, 20, 10, 0, path=reverse("core:contact"))
        self.assertIn("Live chat · closed now", closed)
        self.assertIn("Mon–Sat, 08:00–18:00", closed)

    def test_not_for_staff_and_off_without_link(self):
        staff = User.objects.create_user("staff@x.com", "pw-12345!", is_staff=True)
        self.client.force_login(staff)
        self.assertNotIn("embed.tawk.to", self.page_at(2026, 12, 14, 10, 0))
        self.client.logout()
        self.site.live_chat_link = ""
        self.site.save()
        cache.clear()
        self.assertNotIn("embed.tawk.to", self.page_at(2026, 12, 14, 10, 0))

    def test_signed_in_customer_name_goes_to_chat(self):
        User.objects.create_user("ama@x.com", "pw-12345!", first_name="Ama", last_name="Mensah")
        self.client.login(username="ama@x.com", password="pw-12345!")
        page = self.page_at(2026, 12, 14, 10, 0)
        self.assertIn('id="chat-name" type="application/json">"Ama Mensah"', page)

    def test_link_or_embed_code_accepted(self):
        from django.core.exceptions import ValidationError
        from core.models import tawk_ids, validate_tawk_link
        self.assertEqual(tawk_ids(self.LINK), ("64f1a2b3c4d5e6f7a8b9c0d1", "1h9abcdef"))
        code = "s1.src='https://embed.tawk.to/64f1a2b3c4d5e6f7a8b9c0d1/default';"
        self.assertEqual(tawk_ids(code), ("64f1a2b3c4d5e6f7a8b9c0d1", "default"))
        with self.assertRaises(ValidationError):
            validate_tawk_link("https://example.com/chat")


class SellerGuideTests(MarketplaceTestCase):
    def test_guide_shows_live_figures_and_is_linked(self):
        from django.test import override_settings
        with override_settings(MARKETPLACE_COMMISSION_PERCENT="12", PAYOUT_HOLD_DAYS=5):
            page = self.client.get(reverse("core:seller_guide"))
        self.assertContains(page, "minus our 12% commission")
        self.assertContains(page, "at least 5 days ago")
        self.assertNotContains(page, "Pickup station orders")  # no station set up yet
        self.assertContains(self.client.get(reverse("core:sell")), reverse("core:seller_guide"))
        self.client.force_login(self.vendor_a)
        self.assertContains(self.client.get(reverse("stores:dashboard")), "Seller guide")

    def test_station_section_appears_once_a_station_exists(self):
        from parcels.models import Hub
        Hub.objects.create(name="Accra Station", city="Accra", region="Greater Accra", address="Ring Road",
                           is_pickup_station=True)
        self.assertContains(self.client.get(reverse("core:seller_guide")), "Pickup station orders")


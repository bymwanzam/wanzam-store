"""Coupons, delivery fees by region and the wishlist."""
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from catalog.models import WishlistItem
from core.tests import CHECKOUT_URL, PAYSWITCH, MarketplaceTestCase
from orders.models import Coupon, DeliveryRate, Order
from payments.models import Payment


def make_coupon(code="SAVE10", **kw):
    kw.setdefault("kind", Coupon.Kind.PERCENT)
    kw.setdefault("value", Decimal("10"))
    return Coupon.objects.create(code=code, **kw)


class DeliveryRateTests(MarketplaceTestCase):
    def test_region_rate_is_charged(self):
        DeliveryRate.objects.create(region="Northern", fee=Decimal("45.00"), estimate="3-5 days")
        self.client.force_login(self.shopper)
        self.add(self.pa)
        resp = self.client.post(reverse("orders:checkout"), {
            "full_name": "Ama", "email": "c@x.com", "phone": "0240000000", "address": "1 Main St",
            "city": "Tamale", "region": "Northern", "payment_method": "cod",
        })
        order = Order.objects.get()
        self.assertRedirects(resp, order.get_absolute_url())
        self.assertEqual((order.shipping, order.total), (Decimal("45.00"), Decimal("145.00")))

    def test_region_without_rate_uses_default(self):
        DeliveryRate.objects.create(region="Northern", fee=Decimal("45.00"))
        self.client.force_login(self.shopper)
        self.add(self.pa)
        self.checkout()  # Greater Accra: no rate
        self.assertEqual(Order.objects.get().shipping, Decimal("20.00"))

    def test_region_free_over_threshold(self):
        DeliveryRate.objects.create(region="Greater Accra", fee=Decimal("15.00"), free_over=Decimal("100.00"))
        self.assertEqual(DeliveryRate.shipping_for(Decimal("99.99"), "Greater Accra"), Decimal("15.00"))
        self.assertEqual(DeliveryRate.shipping_for(Decimal("100.00"), "Greater Accra"), Decimal("0.00"))
        self.assertEqual(DeliveryRate.shipping_for(Decimal("500.00"), "Volta"), Decimal("0.00"))  # default rule
        self.assertEqual(DeliveryRate.shipping_for(Decimal("0"), "Volta"), Decimal("0.00"))

    def test_region_is_required(self):
        self.client.force_login(self.shopper)
        self.add(self.pa)
        resp = self.client.post(reverse("orders:checkout"), {
            "full_name": "Ama", "email": "c@x.com", "phone": "0240000000", "address": "1 Main St",
            "city": "Accra", "region": "", "payment_method": "cod",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Order.objects.exists())

    def test_checkout_page_has_rates_for_the_script(self):
        DeliveryRate.objects.create(region="Volta", fee=Decimal("30.00"), estimate="2-4 days")
        self.client.force_login(self.shopper)
        self.add(self.pa)
        resp = self.client.get(reverse("orders:checkout"))
        rates = resp.context["pricing"]["rates"]
        self.assertEqual(rates["Volta"], ["30.00", "500.00", "2-4 days", "2.00", "5.00"])
        self.assertEqual(rates["Ashanti"][0], "20.00")
        self.assertEqual(resp.context["pricing"]["weight"], "0.50")


class WeightDeliveryTests(MarketplaceTestCase):
    """Delivery is priced by region and by the order's weight, not one flat fee."""

    def test_fee_rises_per_extra_kg(self):
        DeliveryRate.objects.create(region="Northern", fee=Decimal("40.00"), included_kg=Decimal("2"),
                                    per_extra_kg=Decimal("6.00"), free_over=Decimal("100000"))
        fee = lambda kg: DeliveryRate.shipping_for(Decimal("100"), "Northern", Decimal(kg))
        self.assertEqual(fee("0.5"), Decimal("40.00"))
        self.assertEqual(fee("2"), Decimal("40.00"))
        self.assertEqual(fee("2.1"), Decimal("46.00"))  # part of a kg counts as a whole one
        self.assertEqual(fee("10"), Decimal("88.00"))

    def test_regions_without_a_row_use_the_default_weight_pricing(self):
        # Defaults: 20.00 up to 2 kg, then 5.00 per extra kg; free from 500.
        self.assertEqual(DeliveryRate.shipping_for(Decimal("100"), "Volta", Decimal("5")), Decimal("35.00"))

    def test_checkout_charges_for_the_cart_weight(self):
        self.pa.weight_kg = Decimal("3.5")
        self.pa.save()
        self.client.force_login(self.shopper)
        self.add(self.pa, 2)  # 7 kg: 5 kg over the included 2
        self.checkout()
        self.assertEqual(Order.objects.get().shipping, Decimal("45.00"))

    def test_heavier_items_cost_more_to_the_same_region(self):
        self.pb.weight_kg = Decimal("12")
        self.pb.save()
        self.client.force_login(self.shopper)
        self.add(self.pb)
        self.checkout()
        self.assertEqual(Order.objects.get().shipping, Decimal("70.00"))  # 20 + 10 extra kg x 5


class CouponTests(MarketplaceTestCase):
    def apply(self, code):
        return self.client.post(reverse("cart:coupon_apply"), {"code": code}, follow=True)

    def test_percent_coupon_end_to_end(self):
        make_coupon("save10", max_discount=Decimal("15"))
        self.client.force_login(self.shopper)
        self.add(self.pa, 2)  # 200
        resp = self.apply(" save 10 ")  # spaces and case don't matter
        self.assertEqual(resp.context["totals"].discount, Decimal("15.00"))  # 10% = 20, capped at 15
        self.checkout()
        order = Order.objects.get()
        self.assertEqual((order.coupon_code, order.discount), ("SAVE10", Decimal("15.00")))
        self.assertEqual(order.total, Decimal("205.00"))  # 200 + 20 delivery - 15
        # The marketplace pays for it: the vendor's share is unchanged.
        item = order.items.get()
        self.assertEqual((item.line_total, item.commission), (Decimal("200.00"), Decimal("20.00")))
        self.assertNotIn("cart_coupon", self.client.session)

    def test_amount_coupon_never_exceeds_items(self):
        c = make_coupon("BIG", kind=Coupon.Kind.AMOUNT, value=Decimal("500"))
        self.assertEqual(c.discount_for(Decimal("100.00"), Decimal("20.00")), Decimal("100.00"))

    def test_free_delivery_coupon(self):
        make_coupon("SHIPFREE", kind=Coupon.Kind.FREE_DELIVERY, value=0)
        self.client.force_login(self.shopper)
        self.add(self.pa)
        self.apply("SHIPFREE")
        self.checkout()
        order = Order.objects.get()
        self.assertEqual((order.shipping, order.discount, order.total), (Decimal("20.00"), Decimal("20.00"), Decimal("100.00")))

    def test_unknown_expired_and_future_codes_are_refused(self):
        make_coupon("OLD", ends_at=timezone.now() - timedelta(minutes=1), starts_at=timezone.now() - timedelta(days=2))
        make_coupon("SOON", starts_at=timezone.now() + timedelta(days=1))
        make_coupon("OFF", is_active=False)
        self.add(self.pa)
        for code, text in [("NOPE", "t valid"), ("OLD", "expired"), ("SOON", "t valid"), ("OFF", "t valid")]:
            with self.subTest(code=code):
                resp = self.apply(code)
                self.assertContains(resp, text)
                self.assertNotIn("cart_coupon", self.client.session)

    def test_min_spend_is_kept_and_applies_once_reached(self):
        make_coupon("MIN150", min_subtotal=Decimal("150"))
        self.add(self.pa)  # 100
        resp = self.apply("MIN150")
        self.assertContains(resp, "Spend at least")
        self.assertEqual(self.client.session["cart_coupon"], "MIN150")
        self.assertEqual(resp.context["totals"].discount, 0)
        self.add(self.pb)  # 150
        resp = self.client.get(reverse("cart:detail"))
        self.assertEqual(resp.context["totals"].discount, Decimal("15.00"))

    def test_checkout_drops_a_code_that_no_longer_applies(self):
        make_coupon("MIN150", min_subtotal=Decimal("150"))
        self.client.force_login(self.shopper)
        self.add(self.pa)
        self.apply("MIN150")
        resp = self.client.get(reverse("orders:checkout"))
        self.assertContains(resp, "was removed")
        self.assertNotIn("cart_coupon", self.client.session)

    def test_per_customer_and_total_limits(self):
        make_coupon("ONCE", max_uses_per_customer=1)
        self.client.force_login(self.shopper)
        self.add(self.pb)
        self.apply("ONCE")
        self.checkout()
        self.add(self.pb)
        resp = self.apply("ONCE")
        self.assertContains(resp, "already used")

        # Cancelling the order gives the use back.
        Order.objects.get().cancel()
        resp = self.apply("ONCE")
        self.assertEqual(resp.context["totals"].discount, Decimal("5.00"))

        make_coupon("TWO", max_uses=1, max_uses_per_customer=None)
        coupon = Coupon.objects.get(code="TWO")
        Order.objects.create(user=self.vendor_a, full_name="x", email="a@x.com", phone="1", address="x",
                             city="x", coupon=coupon)
        resp = self.apply("TWO")
        self.assertContains(resp, "fully used")

    def test_first_order_only(self):
        make_coupon("HELLO", first_order_only=True)
        self.client.force_login(self.shopper)
        self.add(self.pb)
        self.checkout()
        self.add(self.pb)
        resp = self.apply("HELLO")
        self.assertContains(resp, "first orders only")

    def test_code_used_up_during_checkout_stops_the_order(self):
        make_coupon("LAST", max_uses=1, max_uses_per_customer=None)
        self.client.force_login(self.shopper)
        self.add(self.pa)
        self.apply("LAST")
        # Someone else uses the last one before this customer presses "Place order".
        Order.objects.create(user=self.vendor_a, full_name="x", email="a@x.com", phone="1", address="x",
                             city="x", coupon=Coupon.objects.get(code="LAST"))
        resp = self.checkout()
        self.assertRedirects(resp, reverse("cart:detail"), fetch_redirect_response=False)
        self.assertEqual(Order.objects.filter(user=self.shopper).count(), 0)

    def test_remove_coupon(self):
        make_coupon()
        self.add(self.pa)
        self.apply("SAVE10")
        self.client.post(reverse("cart:coupon_remove"))
        self.assertNotIn("cart_coupon", self.client.session)

    @override_settings(**PAYSWITCH)
    def test_online_payment_charges_the_discounted_total(self):
        make_coupon()
        self.client.force_login(self.shopper)
        self.add(self.pa)
        self.apply("SAVE10")
        with mock.patch("payments.payswitch.initiate", return_value=CHECKOUT_URL):
            self.checkout("online")
            order = Order.objects.get()
            self.client.get(reverse("payments:pay_order", args=[order.number]))
        self.assertEqual(order.total, Decimal("110.00"))  # 100 + 20 - 10
        self.assertEqual(Payment.objects.get().amount, Decimal("110.00"))

    def test_coupon_validation_in_admin(self):
        c = Coupon(code="x", kind=Coupon.Kind.PERCENT, value=Decimal("150"))
        with self.assertRaises(Exception):
            c.full_clean()


class WishlistTests(MarketplaceTestCase):
    def test_toggle_and_list(self):
        self.client.force_login(self.shopper)
        url = reverse("catalog:wishlist_toggle", args=[self.pa.pk])
        self.client.post(url, {"next": "/shop/"})
        self.assertTrue(WishlistItem.objects.filter(user=self.shopper, product=self.pa).exists())
        resp = self.client.get(reverse("catalog:wishlist"))
        self.assertContains(resp, "Phone")
        self.assertContains(resp, 'aria-pressed="true"')
        self.client.post(url)
        self.assertFalse(WishlistItem.objects.exists())

    def test_anonymous_is_sent_to_sign_in(self):
        resp = self.client.post(reverse("catalog:wishlist_toggle", args=[self.pa.pk]), {"next": "/shop/"})
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("accounts:login"), resp["Location"])
        self.assertIn("next=%2Fshop%2F", resp["Location"])
        self.assertFalse(WishlistItem.objects.exists())

    def test_offsite_next_is_ignored(self):
        self.client.force_login(self.shopper)
        resp = self.client.post(reverse("catalog:wishlist_toggle", args=[self.pa.pk]), {"next": "https://evil.example/"})
        self.assertEqual(resp["Location"], self.pa.get_absolute_url())

    def test_unlisted_products_are_hidden(self):
        WishlistItem.objects.create(user=self.shopper, product=self.pa)
        self.pa.is_active = False
        self.pa.save()
        self.client.force_login(self.shopper)
        resp = self.client.get(reverse("catalog:wishlist"))
        self.assertNotContains(resp, ">Phone<")
        self.assertContains(resp, "Nothing saved yet")

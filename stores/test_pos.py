"""Vendor point of sale: ringing up walk-in sales, stock, voiding, and who can see what."""
import json
from decimal import Decimal

from django.urls import reverse

from catalog.models import Product, ProductVariant
from core.tests import MarketplaceTestCase
from stores import payouts, pos
from stores.models import PosSale


class PosTests(MarketplaceTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendor_a)

    def ring(self, lines, **data):
        data.setdefault("payment_method", "cash")
        return self.client.post(reverse("stores:pos"), {"lines": json.dumps(lines), **data})

    def test_register_lists_only_own_products(self):
        resp = self.client.get(reverse("stores:pos"))
        self.assertEqual(resp.status_code, 200)
        names = [p["name"] for p in resp.context["products"]]
        self.assertEqual(names, ["Phone"])

    def test_cash_sale_takes_stock_and_gives_change(self):
        resp = self.ring([{"product": self.pa.pk, "qty": 2}], discount="10", tendered="200")
        sale = PosSale.objects.get()
        self.assertRedirects(resp, f"{sale.get_absolute_url()}?new=1")
        self.assertEqual((sale.subtotal, sale.discount, sale.total), (Decimal("200.00"), Decimal("10.00"), Decimal("190.00")))
        self.assertEqual(sale.change, Decimal("10.00"))
        self.assertEqual(sale.sold_by, self.vendor_a)
        self.pa.refresh_from_db()
        self.assertEqual(self.pa.stock, 1)
        self.assertContains(self.client.get(sale.get_absolute_url()), "190.00")

    def test_repeated_lines_merge_and_stock_is_checked(self):
        self.ring([{"product": self.pa.pk, "qty": 2}, {"product": self.pa.pk, "qty": 2}])
        self.assertFalse(PosSale.objects.exists())
        self.pa.refresh_from_db()
        self.assertEqual(self.pa.stock, 3)

    def test_refused_sale_keeps_the_cart(self):
        resp = self.ring([{"product": self.pa.pk, "qty": 9}])
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Only 3 of Phone in stock.")
        self.assertEqual(resp.context["start_lines"], [{"product": self.pa.pk, "variant": None, "qty": 9}])

    def test_cannot_sell_another_stores_product(self):
        self.ring([{"product": self.pb.pk, "qty": 1}])
        self.assertFalse(PosSale.objects.exists())
        self.pb.refresh_from_db()
        self.assertEqual(self.pb.stock, 10)

    def test_short_cash_and_bad_input_are_refused(self):
        self.ring([{"product": self.pa.pk, "qty": 1}], tendered="50")
        self.ring([{"product": self.pa.pk, "qty": 1}], discount="500")
        self.ring([{"product": self.pa.pk, "qty": 0}])
        self.ring([{"product": self.pa.pk, "qty": 1}], payment_method="bitcoin")
        self.client.post(reverse("stores:pos"), {"lines": "not json", "payment_method": "cash"})
        self.assertFalse(PosSale.objects.exists())

    def test_momo_sale_keeps_reference_and_ignores_cash(self):
        self.ring([{"product": self.pa.pk, "qty": 1}], payment_method="momo", reference="MP99", tendered="500")
        sale = PosSale.objects.get()
        self.assertEqual((sale.reference, sale.amount_tendered), ("MP99", None))

    def test_variants(self):
        red = ProductVariant.objects.create(product=self.pa, name="Red", stock=2, price=Decimal("120.00"))
        ProductVariant.objects.create(product=self.pa, name="Blue", stock=4)
        self.ring([{"product": self.pa.pk, "qty": 1}])  # must choose an option
        self.assertFalse(PosSale.objects.exists())
        self.ring([{"product": self.pa.pk, "variant": red.pk, "qty": 2}])
        sale = PosSale.objects.get()
        self.assertEqual((sale.total, sale.items.get().name), (Decimal("240.00"), "Phone (Red)"))
        red.refresh_from_db()
        self.pa.refresh_from_db()
        self.assertEqual((red.stock, self.pa.stock), (0, 4))

    def test_void_returns_stock_once(self):
        self.ring([{"product": self.pa.pk, "qty": 2}])
        sale = PosSale.objects.get()
        url = reverse("stores:pos_void", args=[sale.number])
        self.client.post(url, {"reason": "Wrong phone"})
        self.client.post(url)
        sale.refresh_from_db()
        self.pa.refresh_from_db()
        self.assertTrue(sale.is_voided)
        self.assertEqual((self.pa.stock, sale.void_reason), (3, "Wrong phone"))

    def test_sales_list_totals_and_no_payout(self):
        self.ring([{"product": self.pa.pk, "qty": 1}])
        self.ring([{"product": self.pa.pk, "qty": 1}], payment_method="momo")
        voided = PosSale.objects.first()
        pos.void_sale(voided)
        resp = self.client.get(reverse("stores:pos_sales"))
        s = resp.context["s"]
        self.assertEqual((s["total"], s["count"], s["voided"]), (Decimal("100.00"), 1, 1))
        # The vendor already has this money: nothing is owed through payouts.
        self.assertEqual(payouts.balances(self.store_a)["available"], 0)

    def test_other_vendors_cannot_see_or_void(self):
        self.ring([{"product": self.pa.pk, "qty": 1}])
        sale = PosSale.objects.get()
        self.client.force_login(self.vendor_b)
        self.assertEqual(self.client.get(sale.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.post(reverse("stores:pos_void", args=[sale.number])).status_code, 404)
        self.client.force_login(self.shopper)
        self.assertRedirects(self.client.get(reverse("stores:pos")), reverse("stores:apply"),
                             fetch_redirect_response=False)


class BarcodeTests(MarketplaceTestCase):
    """Barcodes are typed in the product form and looked up by the register."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendor_a)

    def form(self, **extra):
        data = {
            "name": "Kente Scarf", "category": self.cat.pk, "price": "120.00", "stock": "0", "is_active": "on",
            "variant_label": "Colour",
            "opt-TOTAL_FORMS": "2", "opt-INITIAL_FORMS": "0", "opt-MIN_NUM_FORMS": "0", "opt-MAX_NUM_FORMS": "50",
            "opt-0-name": "Gold", "opt-0-stock": "4", "opt-0-is_active": "on",
            "opt-1-name": "Blue", "opt-1-stock": "6", "opt-1-is_active": "on",
        }
        data.update(extra)
        return self.client.post(reverse("stores:product_create"), data)

    def test_saved_without_spaces_and_sent_to_register(self):
        resp = self.form(barcode=" 600 123 ", **{"opt-0-barcode": "6001", "opt-1-barcode": "6002"})
        self.assertRedirects(resp, reverse("stores:product_list"))
        product = Product.objects.get(name="Kente Scarf")
        self.assertEqual(product.barcode, "600123")
        self.assertEqual(sorted(product.variants.values_list("barcode", flat=True)), ["6001", "6002"])
        register = {p["name"]: p for p in self.client.get(reverse("stores:pos")).context["products"]}
        self.assertEqual(register["Kente Scarf"]["barcode"], "600123")
        self.assertEqual(sorted(v["barcode"] for v in register["Kente Scarf"]["variants"]), ["6001", "6002"])

    def test_barcode_must_be_unique_in_the_store(self):
        self.pa.barcode = "111"
        self.pa.save()
        self.pb.barcode = "222"  # another store may use the same code
        self.pb.save()
        self.assertContains(self.form(barcode="111"), "already uses barcode 111")
        self.assertContains(self.form(**{"opt-0-barcode": "111"}), "already uses barcode 111")
        self.assertContains(self.form(**{"opt-0-barcode": "9", "opt-1-barcode": "9"}), "Two options have the same barcode")
        self.assertFalse(Product.objects.filter(name="Kente Scarf").exists())
        self.assertRedirects(self.form(barcode="222"), reverse("stores:product_list"))

    def test_editing_keeps_own_barcode(self):
        self.pa.barcode = "111"
        self.pa.save()
        resp = self.client.post(reverse("stores:product_edit", args=[self.pa.pk]), {
            "name": "Phone", "category": self.cat.pk, "price": "100.00", "stock": "3", "is_active": "on",
            "barcode": "111", "opt-TOTAL_FORMS": "0", "opt-INITIAL_FORMS": "0", "opt-MIN_NUM_FORMS": "0",
            "opt-MAX_NUM_FORMS": "50",
        })
        self.assertRedirects(resp, reverse("stores:product_list"))

    def test_product_list_finds_by_barcode(self):
        ProductVariant.objects.create(product=self.pa, name="Red", stock=1, barcode="777")
        resp = self.client.get(reverse("stores:product_list"), {"q": "777"})
        self.assertEqual([p.name for p in resp.context["page"]], ["Phone"])


class SalesChannelTests(MarketplaceTestCase):
    """A product is sold online, in the vendor's shop, or both."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendor_a)

    def set_channel(self, channel):
        self.pa.sales_channel = channel
        self.pa.save()

    def register_names(self):
        return [p["name"] for p in self.client.get(reverse("stores:pos")).context["products"]]

    def test_shop_only_is_hidden_online_but_sold_in_store(self):
        self.set_channel(Product.Channel.IN_STORE)
        self.assertEqual(self.client.get(self.pa.get_absolute_url()).status_code, 404)
        self.assertNotIn(self.pa, Product.objects.visible())
        self.client.post(reverse("cart:add", args=[self.pa.pk]), {"quantity": 1})
        self.assertFalse(self.client.session.get("cart"))
        self.assertEqual(self.register_names(), ["Phone"])
        self.client.post(reverse("stores:pos"), {"lines": json.dumps([{"product": self.pa.pk, "qty": 1}]),
                                                 "payment_method": "cash"})
        self.assertEqual(PosSale.objects.count(), 1)

    def test_online_only_is_not_at_the_register(self):
        self.set_channel(Product.Channel.ONLINE)
        self.assertEqual(self.client.get(self.pa.get_absolute_url()).status_code, 200)
        self.assertEqual(self.register_names(), [])
        resp = self.client.post(reverse("stores:pos"), {"lines": json.dumps([{"product": self.pa.pk, "qty": 1}]),
                                                        "payment_method": "cash"})
        self.assertContains(resp, "is not set to be sold in your shop")
        self.assertFalse(PosSale.objects.exists())

    def test_hidden_products_are_not_sold_anywhere(self):
        self.pa.is_active = False
        self.pa.save()
        self.assertEqual(self.register_names(), [])

    def test_chosen_when_adding_a_product(self):
        resp = self.client.get(reverse("stores:product_create"))
        self.assertContains(resp, "Where do you sell it?")
        self.assertContains(resp, 'value="both"')
        data = {"name": "Walk-in Kettle", "category": self.cat.pk, "price": "80.00", "stock": "5", "is_active": "on",
                "sales_channel": "in_store", "opt-TOTAL_FORMS": "0", "opt-INITIAL_FORMS": "0",
                "opt-MIN_NUM_FORMS": "0", "opt-MAX_NUM_FORMS": "50"}
        self.assertRedirects(self.client.post(reverse("stores:product_create"), data), reverse("stores:product_list"))
        self.assertEqual(Product.objects.get(name="Walk-in Kettle").sales_channel, "in_store")
        self.assertContains(self.client.get(reverse("stores:product_list")), "Shop only")

"""Product options (size, colour...) and vendor photo uploads."""
import io
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal

from PIL import Image

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from catalog.models import FlashSale, Product, ProductImage, ProductVariant
from core.tests import MarketplaceTestCase
from orders.models import Order, OrderItem

MEDIA = tempfile.mkdtemp()


def photo(name="p.png"):
    buf = io.BytesIO()
    Image.new("RGB", (20, 20), "red").save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


class VariantTests(MarketplaceTestCase):
    def setUp(self):
        super().setUp()
        self.tee = Product.objects.create(store=self.store_a, category=self.cat, name="Tee", price=Decimal("80.00"),
                                          variant_label="Size")
        self.small = ProductVariant.objects.create(product=self.tee, name="S", stock=2)
        self.large = ProductVariant.objects.create(product=self.tee, name="L", stock=5, price=Decimal("90.00"))
        self.tee.refresh_from_db()

    def add_variant(self, variant, qty=1):
        return self.client.post(reverse("cart:add", args=[self.tee.pk]), {"quantity": qty, "variant": variant.pk})

    def test_stock_is_the_total_of_the_options(self):
        self.assertEqual(self.tee.stock, 7)
        self.small.is_active = False
        self.small.save()
        self.tee.refresh_from_db()
        self.assertEqual(self.tee.stock, 5)

    def test_an_option_must_be_chosen(self):
        resp = self.client.post(reverse("cart:add", args=[self.tee.pk]), {"quantity": 1})
        self.assertRedirects(resp, self.tee.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual(self.client.session.get("cart", {}), {})

    def test_product_page_and_card(self):
        page = self.client.get(self.tee.get_absolute_url())
        self.assertContains(page, 'type="radio" name="variant"', count=2)
        self.assertContains(page, "From")  # options have different prices
        shop = self.client.get(reverse("catalog:product_list"))
        self.assertContains(shop, "Choose size")

    def test_checkout_with_options(self):
        self.client.force_login(self.shopper)
        self.add_variant(self.small, 5)  # capped at the option's stock
        self.add_variant(self.large, 1)
        self.assertEqual(self.client.session["cart"], {f"{self.tee.pk}:{self.small.pk}": 2,
                                                       f"{self.tee.pk}:{self.large.pk}": 1})
        cart = self.client.get(reverse("cart:detail"))
        self.assertContains(cart, "Size: <strong>S</strong>", html=False)
        self.assertEqual(cart.context["subtotal"], Decimal("250.00"))  # 2 x 80 + 1 x 90
        self.checkout()
        order = Order.objects.get()
        names = sorted(order.items.values_list("product_name", "unit_price", "quantity"))
        self.assertEqual(names, [("Tee - L", Decimal("90.00"), 1), ("Tee - S", Decimal("80.00"), 2)])
        for v, left in [(self.small, 0), (self.large, 4)]:
            v.refresh_from_db()
            self.assertEqual(v.stock, left)
        self.tee.refresh_from_db()
        self.assertEqual(self.tee.stock, 4)

        # Cancelling puts each option's units back.
        order.cancel()
        self.small.refresh_from_db()
        self.tee.refresh_from_db()
        self.assertEqual((self.small.stock, self.tee.stock), (2, 7))

    def test_option_sold_out_during_checkout(self):
        self.client.force_login(self.shopper)
        self.add_variant(self.small, 2)
        ProductVariant.objects.filter(pk=self.small.pk).update(stock=1)
        resp = self.checkout()
        self.assertRedirects(resp, reverse("cart:detail"), fetch_redirect_response=False)
        self.assertFalse(Order.objects.exists())

    def test_removed_option_drops_out_of_the_cart(self):
        self.add_variant(self.small)
        self.small.delete()
        resp = self.client.get(reverse("cart:detail"), follow=True)
        self.assertContains(resp, "An unavailable item was removed")
        self.assertEqual(self.client.session["cart"], {})

    def test_update_and_remove_lines_by_key(self):
        self.add_variant(self.large, 1)
        key = f"{self.tee.pk}:{self.large.pk}"
        self.client.post(reverse("cart:update", args=[key]), {"quantity": 3})
        self.assertEqual(self.client.session["cart"], {key: 3})
        self.client.post(reverse("cart:remove", args=[key]))
        self.assertEqual(self.client.session["cart"], {})
        self.assertEqual(self.client.post(reverse("cart:update", args=["junk"]), {"quantity": 1}).status_code, 302)

    def test_options_share_the_flash_units(self):
        now = timezone.now()
        FlashSale.objects.create(product=self.tee, sale_price=Decimal("50.00"), starts_at=now - timedelta(hours=1),
                                 ends_at=now + timedelta(hours=1), quantity=2)
        self.client.force_login(self.shopper)
        self.add_variant(self.small, 2)  # takes both flash units
        self.add_variant(self.large, 1)  # normal price
        cart = self.client.get(reverse("cart:detail"))
        self.assertEqual(cart.context["subtotal"], Decimal("190.00"))  # 2 x 50 + 90
        self.client.post(reverse("orders:checkout"), {
            "full_name": "Ama", "email": "c@x.com", "phone": "0240000000", "address": "1 Main St", "city": "Accra",
            "region": "Greater Accra", "payment_method": "cod", "expected_subtotal": "190.00",
        })
        self.assertEqual(Order.objects.get().subtotal, Decimal("190.00"))
        self.assertEqual(OrderItem.objects.filter(flash_sale__isnull=False).count(), 1)


@override_settings(MEDIA_ROOT=MEDIA)
class VendorProductFormTests(MarketplaceTestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def form_data(self, **extra):
        data = {
            "name": "Kente Scarf", "category": self.cat.pk, "price": "120.00", "stock": "0", "is_active": "on",
            "variant_label": "Colour",
            "opt-TOTAL_FORMS": "3", "opt-INITIAL_FORMS": "0", "opt-MIN_NUM_FORMS": "0", "opt-MAX_NUM_FORMS": "50",
            "opt-0-name": "Gold", "opt-0-stock": "4", "opt-0-is_active": "on",
            "opt-1-name": "Blue", "opt-1-stock": "6", "opt-1-price": "130.00", "opt-1-is_active": "on",
            "opt-2-name": "", "opt-2-stock": "0", "opt-2-is_active": "on",
        }
        data.update(extra)
        return data

    def test_create_with_options_and_photos(self):
        self.client.force_login(self.vendor_a)
        data = self.form_data()
        data["new_photos"] = [photo("a.png"), photo("b.png")]
        resp = self.client.post(reverse("stores:product_create"), data)
        self.assertRedirects(resp, reverse("stores:product_list"))
        product = Product.objects.get(name="Kente Scarf")
        self.assertEqual(sorted(product.variants.values_list("name", "stock")), [("Blue", 6), ("Gold", 4)])
        self.assertEqual(product.stock, 10)
        self.assertEqual(product.gallery.count(), 2)

        # Edit: remove a photo and an option.
        blue = product.variants.get(name="Blue")
        gold = product.variants.get(name="Gold")
        first_photo = product.gallery.first()
        edit = self.form_data(**{
            "opt-TOTAL_FORMS": "2", "opt-INITIAL_FORMS": "2",
            "opt-0-id": gold.pk, "opt-0-name": "Gold", "opt-0-stock": "4", "opt-0-is_active": "on",
            "opt-1-id": blue.pk, "opt-1-name": "Blue", "opt-1-stock": "6", "opt-1-DELETE": "on",
            "remove_photo": [first_photo.pk],
        })
        for key in ["opt-2-name", "opt-2-stock", "opt-2-is_active", "opt-1-price"]:
            edit.pop(key, None)
        resp = self.client.post(reverse("stores:product_edit", args=[product.pk]), edit)
        self.assertRedirects(resp, reverse("stores:product_list"))
        product.refresh_from_db()
        self.assertEqual(list(product.variants.values_list("name", flat=True)), ["Gold"])
        self.assertEqual(product.stock, 4)
        self.assertEqual(product.gallery.count(), 1)

    def test_duplicate_option_names_are_refused(self):
        self.client.force_login(self.vendor_a)
        resp = self.client.post(reverse("stores:product_create"), self.form_data(**{"opt-1-name": "gold"}))
        self.assertContains(resp, "Two options have the same name")
        self.assertFalse(Product.objects.filter(name="Kente Scarf").exists())

    def test_photo_limit(self):
        self.client.force_login(self.vendor_a)
        for i in range(8):
            ProductImage.objects.create(product=self.pa, image=f"products/gallery/x{i}.png")
        data = {"name": "Phone", "category": self.cat.pk, "price": "100.00", "stock": "3", "is_active": "on",
                "opt-TOTAL_FORMS": "0", "opt-INITIAL_FORMS": "0", "opt-MIN_NUM_FORMS": "0",
                "opt-MAX_NUM_FORMS": "50", "new_photos": [photo()]}
        resp = self.client.post(reverse("stores:product_edit", args=[self.pa.pk]), data)
        self.assertContains(resp, "up to 8 extra photos")

    def test_cannot_remove_another_stores_photo(self):
        other = ProductImage.objects.create(product=self.pb, image="products/gallery/other.png")
        self.client.force_login(self.vendor_a)
        data = {"name": "Phone", "category": self.cat.pk, "price": "100.00", "stock": "3", "is_active": "on",
                "opt-TOTAL_FORMS": "0", "opt-INITIAL_FORMS": "0", "opt-MIN_NUM_FORMS": "0",
                "opt-MAX_NUM_FORMS": "50", "remove_photo": [other.pk]}
        self.client.post(reverse("stores:product_edit", args=[self.pa.pk]), data)
        self.assertTrue(ProductImage.objects.filter(pk=other.pk).exists())

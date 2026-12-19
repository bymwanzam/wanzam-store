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

from catalog.models import FlashSale, Product, ProductImage, ProductVariant, Review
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


class CategoryMenuTests(MarketplaceTestCase):
    """The category bar's drop-down panels and the phone menu."""

    def setUp(self):
        super().setUp()
        from catalog.menu import clear_menu_cache
        clear_menu_cache()

    def test_menu_lists_subcategories_stores_and_best_sellers(self):
        from catalog.menu import build_menu
        from catalog.models import Category
        phones = Category.objects.create(name="Phones", parent=self.cat)
        Category.objects.create(name="Android", parent=phones)
        Category.objects.create(name="Cables", parent=self.cat)
        self.pb.category = phones
        self.pb.save()
        order = Order.objects.create(user=self.shopper, full_name="C", email="c@x.com", phone="0240000000",
                                     address="1", city="Accra", subtotal=50, total=50)
        OrderItem.objects.create(order=order, product=self.pb, store=self.store_b, product_name="Speaker",
                                 unit_price=50, quantity=4, line_total=200)
        hidden = Product.objects.create(store=self.store_a, category=self.cat, name="Unlisted", price=1, is_active=False)

        menu = build_menu()
        self.assertEqual([c["name"] for c in menu], ["Gadgets"])
        gadgets = menu[0]
        self.assertEqual(gadgets["icon"], "more")
        self.assertEqual([(g["name"], [l["name"] for l in g["links"]]) for g in gadgets["groups"]],
                         [("Cables", []), ("Phones", ["Android"])])
        # Best seller first, and products from subcategories count; unlisted products never show.
        self.assertEqual([p["name"] for p in gadgets["products"]], ["Speaker", "Phone"])
        self.assertNotIn(hidden.name, [p["name"] for p in gadgets["products"]])
        self.assertEqual({s["name"] for s in gadgets["stores"]}, {"Store A", "Store B"})

    def test_icon_is_guessed_from_the_name(self):
        from catalog.models import Category
        guesses = {n: Category(name=n).menu_icon for n in
                   ["Phones & Tablets", "Health & Beauty", "Baby Products", "Gaming", "Cardigans", "Women"]}
        self.assertEqual(guesses, {"Phones & Tablets": "phone", "Health & Beauty": "beauty", "Baby Products": "baby",
                                   "Gaming": "gaming", "Cardigans": "more", "Women": "fashion"})
        self.assertEqual(Category(name="Gadgets", icon="gift").menu_icon, "gift")

    def test_pages_show_the_menu_and_category_changes_refresh_it(self):
        from catalog.models import Category
        page = self.client.get(reverse("core:home"))
        self.assertContains(page, 'data-mega="gadgets"')
        self.assertContains(page, 'id="mega-gadgets"')
        self.assertContains(page, 'data-drawer-open')
        with self.captureOnCommitCallbacks(execute=True):
            Category.objects.create(name="Fashion")
        page = self.client.get(reverse("core:home"))
        self.assertContains(page, 'data-mega="fashion"')

    def test_category_page_marks_its_top_category_active(self):
        from catalog.models import Category
        sub = Category.objects.create(name="Phones", parent=self.cat)
        page = self.client.get(sub.get_absolute_url())
        self.assertContains(page, 'data-mega="gadgets" aria-controls="mega-gadgets" aria-expanded="false" class="active"')


class BrandTests(MarketplaceTestCase):
    def test_seller_types_a_brand_and_the_same_name_is_reused(self):
        from catalog.models import Brand
        self.client.force_login(self.vendor_a)
        data = {"name": "Galaxy A15", "category": self.cat.pk, "brand_name": "  samsung ", "price": "900", "stock": "2",
                "is_active": "on", "opt-TOTAL_FORMS": "0", "opt-INITIAL_FORMS": "0"}
        Brand.objects.create(name="Samsung")
        resp = self.client.post(reverse("stores:product_create"), data)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Product.objects.get(name="Galaxy A15").brand.name, "Samsung")
        self.assertEqual(Brand.objects.count(), 1)
        resp = self.client.post(reverse("stores:product_create"), {**data, "name": "Bag", "brand_name": "Kente Co"})
        self.assertEqual(Product.objects.get(name="Bag").brand.name, "Kente Co")
        resp = self.client.post(reverse("stores:product_create"), {**data, "name": "Plain", "brand_name": ""})
        self.assertIsNone(Product.objects.get(name="Plain").brand)

    def test_brand_filter_search_and_product_page(self):
        from catalog.menu import build_menu
        from catalog.models import Brand
        nova = Brand.objects.create(name="Nova")
        self.pa.brand = nova
        self.pa.save()
        page = self.client.get(reverse("catalog:product_list"), {"brand": "nova"})
        self.assertEqual([p.pk for p in page.context["page"].object_list], [self.pa.pk])
        self.assertContains(page, "<h1>Nova</h1>", html=True)
        self.assertContains(page, 'name="brand" value="nova"')
        found = self.client.get(reverse("catalog:product_list"), {"q": "nova"})
        self.assertEqual([p.pk for p in found.context["page"].object_list], [self.pa.pk])
        detail = self.client.get(self.pa.get_absolute_url())
        self.assertContains(detail, "Similar products from Nova")
        self.assertEqual(build_menu()[0]["brands"], [{"name": "Nova", "url": self.cat.get_absolute_url() + "?brand=nova"}])


class OptionTypeWidgetTests(MarketplaceTestCase):
    """The product's "Options" is picked from a list, with "Other…" for anything else."""

    def post(self, **extra):
        self.client.force_login(self.vendor_a)
        data = {"name": "Tee", "category": self.cat.pk, "price": "50", "stock": "1", "is_active": "on",
                "opt-TOTAL_FORMS": "0", "opt-INITIAL_FORMS": "0", **extra}
        self.client.post(reverse("stores:product_create"), data)
        return Product.objects.get(name="Tee").variant_label

    def test_picked_from_the_list(self):
        self.assertEqual(self.post(variant_label_0="Size / Colour", variant_label_1=""), "Size / Colour")

    def test_other_uses_the_typed_text(self):
        self.assertEqual(self.post(variant_label_0="__other__", variant_label_1="  Ring size "), "Ring size")

    def test_none(self):
        self.assertEqual(self.post(variant_label_0="", variant_label_1="ignored"), "")

    def test_existing_values_show_selected(self):
        from catalog.forms import OptionTypeWidget
        w = OptionTypeWidget()
        self.assertEqual(w.decompress("colour"), ["Colour", ""])
        self.assertEqual(w.decompress("Ring size"), ["__other__", "Ring size"])
        self.assertEqual(w.decompress(""), ["", ""])

    def test_admin_page_shows_the_drop_down(self):
        from accounts.models import User
        admin = User.objects.create_superuser("boss@x.com", "pw-12345!")
        self.client.force_login(admin)
        page = self.client.get(reverse("admin:catalog_product_change", args=[self.pa.pk]))
        self.assertContains(page, 'name="variant_label_0"')
        self.assertContains(page, 'Other… (type it)')


class OptionOrderTests(MarketplaceTestCase):
    """Ticked or typed in any order, options are listed S, M, L... (and M / Black, M / White, L / Black...)."""

    def save_options(self, label, names):
        self.client.force_login(self.vendor_a)
        data = {"name": "Tee", "category": self.cat.pk, "price": "50", "stock": "0", "is_active": "on",
                "variant_label_0": label, "variant_label_1": "",
                "opt-TOTAL_FORMS": str(len(names)), "opt-INITIAL_FORMS": "0"}
        for i, n in enumerate(names):
            data.update({f"opt-{i}-name": n, f"opt-{i}-stock": "1", f"opt-{i}-is_active": "on"})
        self.client.post(reverse("stores:product_create"), data)
        return [v.name for v in Product.objects.get(name="Tee").variants.all()]

    def test_sizes_in_standard_order(self):
        self.assertEqual(self.save_options("Size", ["XXXL", "M", "Custom fit", "xl", "L"]), ["M", "L", "xl", "XXXL", "Custom fit"])

    def test_combinations(self):
        self.assertEqual(self.save_options("Size / Colour", ["L / White", "M / White", "L / Black", "M / Black"]),
                         ["M / Black", "M / White", "L / Black", "L / White"])

    def test_free_types_keep_the_order_typed(self):
        self.assertEqual(self.save_options("Flavour", ["Vanilla", "Chocolate"]), ["Vanilla", "Chocolate"])

    def test_presets_for(self):
        from catalog.forms import presets_for
        self.assertEqual(presets_for("size")[0][:3], ["XS", "S", "M"])
        self.assertEqual(len(presets_for("Size / Colour")), 2)
        self.assertIsNone(presets_for("Flavour"))
        self.assertIsNone(presets_for(""))


class ProductPageSidebarTests(MarketplaceTestCase):
    def test_page_shows_delivery_and_seller_panels(self):
        from orders.models import DeliveryRate
        DeliveryRate.objects.create(region="Upper East", fee=Decimal("45.00"), estimate="4-6 days")
        self.pa.warranty = "1 year warranty"
        self.pa.weight_kg = Decimal("0.8")
        self.pa.save()
        resp = self.client.get(self.pa.get_absolute_url())
        self.assertContains(resp, "Delivery &amp; returns")
        self.assertContains(resp, "1 year warranty")
        self.assertContains(resp, "This item weighs 0.8 kg")
        self.assertContains(resp, "Not enough orders yet to rate this seller.")
        self.assertContains(resp, "Share this product")
        self.assertEqual(resp.context["delivery"]["rates"]["Upper East"][:3], ["45.00", "500.00", "4-6 days"])

    def test_page_says_how_many_are_in_the_cart(self):
        self.add(self.pa, 2)
        resp = self.client.get(self.pa.get_absolute_url())
        self.assertEqual(resp.context["in_cart"], 2)
        self.assertContains(resp, "2 in your cart")

    def test_seller_performance_counts_only_seller_cancellations(self):
        from orders.models import Order, OrderItem
        from stores.performance import seller_performance

        def item(status, **kw):
            order = Order.objects.create(user=self.shopper, full_name="C", email="c@x.com", phone="024", address="x",
                                         city="Accra", region="Greater Accra")
            return OrderItem.objects.create(order=order, product=self.pa, store=self.store_a, product_name="Phone",
                                            unit_price=Decimal("100"), quantity=1, line_total=Decimal("100"),
                                            status=status, **kw)

        for _ in range(8):
            item(OrderItem.Status.DELIVERED, delivered_at=timezone.now())
        item(OrderItem.Status.CANCELLED)  # cancelled by the customer: not held against the seller
        pending = item(OrderItem.Status.PENDING)
        pending.set_status(OrderItem.Status.CANCELLED)  # the seller's own cancellation
        pending.refresh_from_db()
        self.assertTrue(pending.seller_cancelled)

        perf = seller_performance(self.store_a)
        self.assertEqual((perf["orders"], perf["score"]), (9, 89))
        rows = {label: grade for label, grade, _, _ in perf["rows"]}
        self.assertEqual(rows["Shipping speed"], "Excellent")
        self.assertEqual(rows["Cancellation rate"], "Poor")  # 1 of 9 is 11%


class SellerProfileTests(MarketplaceTestCase):
    def deliver(self, user, product):
        from orders.models import Order, OrderItem
        order = Order.objects.create(user=user, full_name="C", email="c@x.com", phone="024", address="x",
                                     city="Accra", region="Greater Accra")
        return OrderItem.objects.create(order=order, product=product, store=product.store, product_name=product.name,
                                        unit_price=Decimal("100"), quantity=1, line_total=Decimal("100"),
                                        status=OrderItem.Status.DELIVERED, delivered_at=timezone.now())

    def test_follow_and_unfollow(self):
        from stores.models import StoreFollow
        url = reverse("catalog:store_follow", args=[self.store_a.slug])
        resp = self.client.post(url)  # signed out: asked to sign in first
        self.assertIn(reverse("accounts:login"), resp["Location"])
        self.assertFalse(StoreFollow.objects.exists())

        self.client.force_login(self.shopper)
        self.client.post(url, {"next": self.pa.get_absolute_url()})
        page = self.client.get(self.pa.get_absolute_url())
        self.assertEqual((page.context["followers"], page.context["following"]), (1, True))
        self.assertContains(page, "Following")
        self.client.post(url)
        self.assertFalse(StoreFollow.objects.exists())

    def test_owner_cannot_follow_own_store(self):
        from stores.models import StoreFollow
        self.client.force_login(self.store_a.owner)
        self.client.post(reverse("catalog:store_follow", args=[self.store_a.slug]))
        self.assertFalse(StoreFollow.objects.exists())
        self.assertNotContains(self.client.get(self.pa.get_absolute_url()), 'class="sx-follow')

    def test_outside_next_is_ignored(self):
        self.client.force_login(self.shopper)
        resp = self.client.post(reverse("catalog:store_follow", args=[self.store_a.slug]), {"next": "https://evil.test/"},
                                HTTP_REFERER="https://evil.test/")
        self.assertEqual(resp["Location"], reverse("catalog:store_profile", args=[self.store_a.slug]))

    def test_profile_page_lists_reviews_with_verified_purchase(self):
        from accounts.models import User
        buyer = User.objects.create_user(email="esther@x.com", password="x", first_name="Esther", last_name="Owusu")
        self.deliver(buyer, self.pa)
        Review.objects.create(product=self.pa, user=buyer, rating=4, title="I loved it", comment="Blends well")
        Review.objects.create(product=self.pa, user=self.shopper, rating=2, comment="Meh")
        resp = self.client.get(reverse("catalog:store_profile", args=[self.store_a.slug]))
        self.assertContains(resp, "Customer Reviews (2)")
        self.assertContains(resp, "I loved it")
        self.assertContains(resp, "by Esther O.")
        self.assertContains(resp, "Verified Purchase", count=1)  # only the buyer who received it
        self.assertContains(resp, "Successful Sales: <strong>1</strong>")
        self.assertContains(resp, "Less than a month")

    def test_reviews_are_paginated(self):
        from accounts.models import User
        for i in range(12):
            u = User.objects.create_user(email=f"r{i}@x.com", password="x")
            Review.objects.create(product=self.pa, user=u, rating=5)
        url = reverse("catalog:store_profile", args=[self.store_a.slug])
        self.assertEqual(len(self.client.get(url).context["page"]), 10)
        self.assertEqual(len(self.client.get(url, {"page": 2}).context["page"]), 2)

    def test_quality_score_and_bands(self):
        from accounts.models import User
        from stores.performance import sales_band, seller_performance, selling_for
        for i, stars in enumerate([5, 5, 4, 2]):
            Review.objects.create(product=self.pa, user=User.objects.create_user(email=f"q{i}@x.com"), rating=stars)
        rows = {label: grade for label, grade, _, _ in seller_performance(self.store_a)["rows"]}
        self.assertEqual(rows["Quality score"], "Good")  # 3 of 4 = 75%
        self.assertEqual([sales_band(n) for n in (7, 10, 120, 1500)], ["7", "10+", "100+", "1,000+"])
        now = timezone.now()
        self.assertEqual(selling_for(now - timedelta(days=400), now), "1 year")
        self.assertEqual(selling_for(now - timedelta(days=65), now), "2 months")

    def test_suspended_store_has_no_profile(self):
        from stores.models import Store
        Store.objects.filter(pk=self.store_a.pk).update(status=Store.Status.SUSPENDED)
        self.assertEqual(self.client.get(reverse("catalog:store_profile", args=[self.store_a.slug])).status_code, 404)

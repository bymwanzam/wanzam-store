"""seed_demo and remove_demo: demo data can be shown, then removed without touching real data."""
import shutil
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings

from accounts.models import User
from catalog.models import Category, Product
from core.models import Banner, ContactPhone
from orders.models import Coupon, DeliveryRate, Order, OrderItem
from parcels.models import Hub, Parcel, Rider
from stores.models import Store



def run(*args):
    out = StringIO()
    call_command(*args, stdout=out)
    return out.getvalue()


class RemoveDemoTests(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        media = override_settings(MEDIA_ROOT=self.media)
        media.enable()
        self.addCleanup(media.disable)
        # Skip drawing the demo pictures (slow); the files still get written, which is what's tested.
        for name in ("product_image", "banner_image"):
            p = mock.patch(f"core.management.commands.seed_demo.{name}", lambda *a, **k: ContentFile(b"demo"))
            p.start()
            self.addCleanup(p.stop)
        run("seed_demo")

        # Real data added after the demo was loaded.
        self.owner = User.objects.create_user("owner@shop.gh", "pw-12345!")
        self.store = Store.objects.create(owner=self.owner, name="Real Shop", status=Store.Status.APPROVED)
        self.phones = Category.objects.get(name="Phones")
        self.real = Product.objects.create(store=self.store, category=self.phones, name="Real Phone",
                                           price=Decimal("500"), stock=5)
        self.buyer = User.objects.create_user("buyer@shop.gh", "pw-12345!")
        self.real_order = self.order(self.buyer, self.real)
        self.demo_product = Product.objects.get(name="Nova Lite 64GB")
        self.test_order = self.order(self.buyer, self.demo_product)  # a client trying the demo

    def order(self, user, product):
        order = Order.objects.create(user=user, full_name="B", email=user.email, phone="0240000000",
                                     address="x", city="Accra")
        OrderItem.objects.create(order=order, product=product, store=product.store, product_name=product.name,
                                 unit_price=product.price, quantity=1, line_total=product.price,
                                 commission=product.price / 10)
        return order

    def test_preview_removes_nothing(self):
        out = run("remove_demo")
        self.assertIn("Nothing was removed", out)
        self.assertIn(self.test_order.number, out)  # real account's order with demo products is listed
        self.assertEqual(Store.objects.count(), 5)

    def test_remove(self):
        demo_files = [p for p in Path(self.media).rglob("*") if p.is_file()]
        self.assertTrue(demo_files)
        with self.captureOnCommitCallbacks(execute=True):  # files are deleted once the removal is committed
            out = run("remove_demo", "--yes")
        self.assertIn("Demo data removed", out)

        self.assertFalse(User.objects.filter(email__endswith="@wanzam.com").exists())
        self.assertEqual(list(Store.objects.all()), [self.store])
        self.assertEqual(list(Product.objects.all()), [self.real])
        self.assertEqual(list(Order.objects.all()), [self.real_order])
        for model in (Parcel, Rider, Banner, ContactPhone, Hub, Coupon):
            self.assertFalse(model.objects.exists(), model.__name__)
        self.assertTrue(DeliveryRate.objects.exists())  # kept unless asked
        self.assertTrue(Category.objects.filter(name="Fashion").exists())
        self.assertFalse(any(p.exists() for p in demo_files))  # photo files deleted too

        self.assertIn("Nothing to remove", run("remove_demo", "--yes"))

    def test_remove_categories_and_rates_keeps_used_ones(self):
        run("remove_demo", "--yes", "--categories", "--delivery-rates")
        self.assertFalse(DeliveryRate.objects.exists())
        self.assertEqual(sorted(Category.objects.values_list("name", flat=True)), ["Electronics", "Phones"])

    def test_staff_demo_account_blocks_removal(self):
        User.objects.filter(email="customer@wanzam.com").update(is_staff=True)
        with self.assertRaisesMessage(Exception, "customer@wanzam.com"):
            run("remove_demo", "--yes")
        self.assertEqual(Store.objects.count(), 5)

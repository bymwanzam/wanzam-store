"""Remove the demo data made by `seed_demo`, after showing it to clients and store owners.

    python manage.py remove_demo          # only shows what would be removed
    python manage.py remove_demo --yes    # removes it

Everything hangs off the demo accounts (the @wanzam.com emails seed_demo made): their stores and products,
and every order, parcel, payment, payout and review linked to them, including test orders that real people
placed on demo products during the demonstration. Demo banners, contact numbers, hubs and coupons go too.
Real stores, products, customers and orders are never touched. Categories and delivery fees are kept
(your real stores need them) unless you add --categories / --delivery-rates.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from accounts.models import User
from catalog.models import Category, Product, ProductImage
from core.models import Banner, ContactPhone
from orders.models import Coupon, DeliveryRate, Order
from parcels.models import CashHandIn, Hub, Parcel, Rider, RiderPayout
from stores.models import Payout, Store

from .seed_demo import CATEGORIES, DELIVERY_RATES, DEMO_PHONES, HUBS, STORES

DEMO_EMAILS = [email for *_, email in STORES] + ["customer@wanzam.com", "rider@wanzam.com"]
DEMO_COUPONS = ["WELCOME10", "FREESHIP"]


class Command(BaseCommand):
    help = "Remove the demo stores, products, accounts, orders and parcels made by seed_demo."

    def add_arguments(self, parser):
        parser.add_argument("--yes", action="store_true", help="really remove (without it, only shows what would go)")
        parser.add_argument("--categories", action="store_true", help="also remove demo categories no product uses")
        parser.add_argument("--delivery-rates", action="store_true", help="also remove the demo delivery fees by region")

    def handle(self, *, yes, categories, delivery_rates, **options):
        users = User.objects.filter(email__in=DEMO_EMAILS)
        staff = list(users.filter(Q(is_staff=True) | Q(is_superuser=True)).values_list("email", flat=True))
        if staff:
            raise CommandError(f"These demo accounts are now staff, so they were left alone: {', '.join(staff)}. "
                               "Remove their staff status first if they really are demo accounts.")
        stores = Store.objects.filter(owner__in=users)
        products = Product.objects.filter(store__in=stores)
        riders = Rider.objects.filter(user__in=users)
        orders = Order.objects.filter(
            Q(user__in=users) | Q(items__store__in=stores) | Q(items__product__in=products)
        ).distinct()
        parcels = Parcel.objects.filter(
            Q(sender__in=users) | Q(order__in=orders) | Q(store__in=stores) | Q(rider__in=riders)
            | Q(events__rider__in=riders) | Q(cash_collected_by__in=riders)
        ).distinct()
        banners = Banner.objects.filter(image__startswith="banners/demo-banner-")
        phones = ContactPhone.objects.filter(number__in=[number for _, number, _ in DEMO_PHONES])
        coupons = Coupon.objects.filter(code__in=DEMO_COUPONS)
        hubs = Hub.objects.filter(name__in=[name for name, *_ in HUBS])
        real_orders = orders.exclude(user__in=users)

        rows = [
            ("demo accounts", users.count()),
            ("demo stores", stores.count()),
            ("products in demo stores", products.count()),
            ("orders (by demo accounts or with demo products)", orders.count()),
            ("parcels (demo, or handled by the demo rider)", parcels.count()),
            ("vendor payouts to demo stores", Payout.objects.filter(store__in=stores).count()),
            ("demo rider hand-ins and payouts", CashHandIn.objects.filter(rider__in=riders).count()
             + RiderPayout.objects.filter(rider__in=riders).count()),
            ("demo banners", banners.count()),
            ("demo contact numbers", phones.count()),
            ("demo hubs", hubs.count()),
            ("demo coupons", coupons.count()),
        ]
        if categories:
            rows.append(("demo categories (only those no product uses)", self._categories().count()))
        if delivery_rates:
            rows.append(("delivery fees by region", self._rates().count()))

        self.stdout.write("Demo data found:")
        for label, n in rows:
            self.stdout.write(f"  {n:>5}  {label}")
        if real_orders.exists():
            self.stdout.write(self.style.WARNING(
                "\nThese orders were placed by real accounts but contain demo products, so they go too:\n"
                + "".join(f"  {o.number}  {o.user.email}  {o.created_at:%Y-%m-%d}\n" for o in real_orders[:30])
            ))
        if not any(n for _, n in rows):
            self.stdout.write(self.style.SUCCESS("Nothing to remove."))
            return
        if not yes:
            self.stdout.write("\nNothing was removed. Run again with --yes to remove the above.")
            return

        files = self._files(products, stores, banners, parcels)
        with transaction.atomic():
            # Children first: orders and parcels protect the accounts, payouts protect the stores.
            parcels_ids = list(parcels.values_list("pk", flat=True))
            order_ids = list(orders.values_list("pk", flat=True))
            Parcel.objects.filter(pk__in=parcels_ids).delete()
            Order.objects.filter(pk__in=order_ids).delete()
            Payout.objects.filter(store__in=stores).delete()
            CashHandIn.objects.filter(rider__in=riders).delete()
            RiderPayout.objects.filter(rider__in=riders).delete()
            users.delete()  # also removes their stores, products, rider profile, reviews and wishlists
            banners.delete()
            phones.delete()
            coupons.delete()
            hubs.exclude(pk__in=Parcel.objects.filter(dropoff_hub__isnull=False).values("dropoff_hub")).delete()
            if categories:
                self._categories().delete()
            if delivery_rates:
                self._rates().delete()
            transaction.on_commit(lambda: self._delete_files(files))

        self.stdout.write(self.style.SUCCESS(f"Demo data removed ({len(files)} photo files deleted)."))

    def _categories(self):
        names = list(CATEGORIES) + [c for children in CATEGORIES.values() for c in children]
        # Sub-categories before their parent; a category still holding products or real sub-categories stays.
        used = Category.objects.filter(Q(products__isnull=False) | Q(children__products__isnull=False))
        return Category.objects.filter(name__in=names).exclude(pk__in=used.values("pk")).exclude(
            children__in=Category.objects.exclude(name__in=names))

    def _rates(self):
        return DeliveryRate.objects.filter(region__in=[region for region, *_ in DELIVERY_RATES])

    def _files(self, products, stores, banners, parcels):
        files = []
        for qs, fields in [
            (products, ["image"]),
            (ProductImage.objects.filter(product__in=products), ["image"]),
            (stores, ["logo"]),
            (banners, ["image", "image_mobile"]),
            (parcels, ["proof_photo"]),
        ]:
            for obj in qs:
                for field in fields:
                    f = getattr(obj, field)
                    if f and f.name:
                        files.append((f.storage, f.name))
        return files

    def _delete_files(self, files):
        for storage, name in files:
            try:
                storage.delete(name)
            except OSError:
                pass

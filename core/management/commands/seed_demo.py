"""Load demo stores, products and accounts. Safe to run more than once.

All images are generated here, so the demo uses no third-party artwork.
"""
import io
import random
from datetime import timedelta
from decimal import Decimal

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont

from accounts.models import User
from catalog.models import Category, FlashSale, Product, Review
from core.models import Banner, ContactPhone, SiteSettings
from parcels import services as parcel_services
from parcels.models import Hub, Parcel, Rider
from stores.models import Store

DEMO_PASSWORD = "wanzam-demo-2026"

CATEGORIES = {
    "Electronics": ["Phones", "Audio", "Accessories"],
    "Fashion": ["Men", "Women"],
    "Home & Kitchen": [],
    "Beauty": [],
    "Groceries": [],
    "Sports": [],
}

PALETTE = {
    "Electronics": ((38, 70, 160), (0, 169, 192)),
    "Fashion": ((236, 64, 122), (255, 152, 0)),
    "Home & Kitchen": ((121, 85, 72), (255, 183, 77)),
    "Beauty": ((171, 71, 188), (244, 143, 177)),
    "Groceries": ((46, 125, 50), (174, 213, 129)),
    "Sports": ((230, 81, 0), (255, 213, 79)),
}

STORES = [
    ("Accra Gadget Hub", "Phones, audio and accessories at fair prices", "Accra", "gadgets@wanzam.com"),
    ("Adinkra Threads", "Modern wear with a West African touch", "Kumasi", "threads@wanzam.com"),
    ("Fresh Basket", "Groceries and home essentials, delivered", "Tema", "basket@wanzam.com"),
    ("Glow Naturals", "Shea, cocoa and natural skin care", "Tamale", "glow@wanzam.com"),
]

# (store index, category, name, price, compare_at, stock, short description)
PRODUCTS = [
    (0, "Phones", "Nova X5 Smartphone 128GB", "1899.00", "2199.00", 14, "6.5-inch display, dual SIM, 5000 mAh battery."),
    (0, "Phones", "Nova Lite 64GB", "1099.00", None, 22, "Everyday phone with a long-lasting battery."),
    (0, "Audio", "Pulse Wireless Earbuds", "249.00", "320.00", 40, "Bluetooth 5.3, 24-hour battery with the case."),
    (0, "Audio", "Boom Mini Bluetooth Speaker", "189.00", None, 18, "Pocket speaker with deep bass, splash resistant."),
    (0, "Audio", "Studio Over-Ear Headphones", "399.00", "459.00", 9, "Soft cushions and active noise reduction."),
    (0, "Accessories", "20W Fast Charger", "79.00", None, 60, "USB-C fast charger for phones and tablets."),
    (0, "Accessories", "10,000 mAh Power Bank", "149.00", "179.00", 35, "Two USB ports, charges a phone up to three times."),
    (0, "Accessories", "Braided USB-C Cable 2m", "39.00", None, 4, "Tough braided cable for daily charging."),
    (1, "Men", "Kente Accent Shirt", "220.00", None, 25, "Cotton shirt with woven kente trim."),
    (1, "Men", "Classic Slim Chinos", "180.00", "210.00", 30, "Stretch cotton chinos in three colours."),
    (1, "Women", "Ankara Wrap Dress", "260.00", "300.00", 16, "Bold Ankara print, adjustable wrap waist."),
    (1, "Women", "Woven Straw Tote", "135.00", None, 12, "Hand-woven tote, perfect for the market or beach."),
    (1, "Women", "Beaded Statement Necklace", "95.00", None, 3, "Handmade glass-bead necklace."),
    (1, "Fashion", "Leather Sandals", "150.00", "175.00", 20, "Hand-stitched leather, cushioned sole."),
    (2, "Groceries", "Jasmine Rice 5kg", "120.00", None, 80, "Fragrant long-grain rice."),
    (2, "Groceries", "Gari Premium 2kg", "35.00", None, 100, "Fine, crunchy cassava gari."),
    (2, "Groceries", "Pure Palm Oil 1L", "45.00", "52.00", 45, "Locally produced red palm oil."),
    (2, "Groceries", "Roasted Groundnuts 500g", "25.00", None, 70, "Lightly salted, freshly roasted."),
    (2, "Home & Kitchen", "Non-stick Cooking Pot Set", "350.00", "420.00", 10, "Three pots with glass lids."),
    (2, "Home & Kitchen", "Electric Kettle 1.8L", "160.00", None, 15, "Fast boil, auto shut-off."),
    (2, "Home & Kitchen", "Woven Storage Baskets (set of 3)", "110.00", None, 0, "Hand-woven baskets for tidy shelves."),
    (3, "Beauty", "Raw Shea Butter 250g", "55.00", None, 50, "Unrefined, rich moisturiser for skin and hair."),
    (3, "Beauty", "Cocoa Butter Body Lotion", "70.00", "85.00", 40, "Light lotion with cocoa butter and vitamin E."),
    (3, "Beauty", "African Black Soap", "30.00", None, 90, "Gentle cleansing bar made with plantain ash."),
    (3, "Beauty", "Moringa Face Oil", "95.00", None, 2, "Lightweight oil for a healthy glow."),
    (3, "Sports", "Yoga Mat 6mm", "120.00", "150.00", 18, "Non-slip mat with a carry strap."),
    (3, "Sports", "Adjustable Skipping Rope", "45.00", None, 33, "Ball-bearing handles, adjustable length."),
    (0, "Sports", "Fitness Smart Band", "299.00", "349.00", 11, "Steps, heart rate and sleep tracking."),
]


def _font(size):
    for name in ("seguibl.ttf", "segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def product_image(name, top_category, seed):
    """A clean, original product tile: soft gradient, shapes, and the product's initials."""
    rnd = random.Random(seed)
    c1, c2 = PALETTE.get(top_category, ((236, 64, 122), (255, 152, 0)))
    size = 600
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * size)
            # pale version of the gradient
            px[x, y] = tuple(int(255 - (255 - (c1[i] + (c2[i] - c1[i]) * t)) * 0.28) for i in range(3))
    d = ImageDraw.Draw(img, "RGBA")
    for _ in range(3):
        r = rnd.randint(70, 170)
        cx, cy = rnd.randint(0, size), rnd.randint(0, size)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(*c2, 45))
    box = 300
    x0, y0 = (size - box) // 2, (size - box) // 2 - 20
    d.rounded_rectangle([x0 + 10, y0 + 16, x0 + box + 10, y0 + box + 16], radius=60, fill=(0, 0, 0, 30))
    d.rounded_rectangle([x0, y0, x0 + box, y0 + box], radius=60, fill=(*c1, 255))
    initials = "".join(w[0] for w in name.replace("&", "").split()[:2]).upper()
    f = _font(140)
    bb = d.textbbox((0, 0), initials, font=f)
    d.text((x0 + (box - (bb[2] - bb[0])) / 2 - bb[0], y0 + (box - (bb[3] - bb[1])) / 2 - bb[1]), initials, font=f, fill="white")
    label = name if len(name) <= 26 else name[:25] + "…"
    f2 = _font(30)
    bb = d.textbbox((0, 0), label, font=f2)
    d.text(((size - (bb[2] - bb[0])) / 2, y0 + box + 50), label, font=f2, fill=(*[int(v * 0.6) for v in c1], 255))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=86)
    return ContentFile(buf.getvalue())


def _lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def banner_image(theme, w=1600, h=600):
    """Original abstract banner art. The left side stays calm because the text sits there."""
    c1, c2 = {
        "shop": ((236, 64, 122), (255, 152, 0)),
        "flash": ((173, 20, 87), (255, 112, 67)),
        "parcels": ((0, 105, 120), (77, 208, 225)),
        "sell": ((94, 53, 177), (236, 64, 122)),
    }[theme]
    # Diagonal gradient, built from a small image and scaled up (fast and smooth).
    small = Image.new("RGB", (64, 24))
    px = small.load()
    for x in range(64):
        for y in range(24):
            px[x, y] = _lerp(c1, c2, min(1, (x / 64) * 0.85 + (y / 24) * 0.25))
    img = small.resize((w, h), Image.BICUBIC).convert("RGBA")
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)

    def white(a):
        return (255, 255, 255, a)

    for cx, cy, r, a in [(1450, 80, 260, 28), (980, 560, 200, 22), (1250, 520, 120, 30), (760, -40, 140, 18)]:
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=white(a))
    if theme == "shop":  # shopping bags
        for x, y, bw, bh, a in [(1060, 170, 230, 270, 235), (1260, 230, 190, 220, 200)]:
            d.rounded_rectangle([x, y, x + bw, y + bh], radius=28, fill=white(a))
            d.arc([x + bw * .28, y - 70, x + bw * .72, y + 60], 180, 360, fill=white(a), width=16)
        d.ellipse([1180, 330, 1250, 400], fill=(*c1, 255))
        d.ellipse([920, 380, 1010, 470], fill=(0, 169, 192, 255))
    elif theme == "flash":  # lightning bolt and sparks
        d.polygon([(1250, 70), (1080, 330), (1200, 330), (1130, 540), (1360, 250), (1230, 250), (1320, 70)],
                  fill=(255, 214, 0, 255))
        for x, y, r in [(980, 160, 14), (1420, 420, 18), (1460, 150, 10), (1010, 470, 10)]:
            d.ellipse([x - r, y - r, x + r, y + r], fill=white(230))
    elif theme == "parcels":  # boxes on a dashed route
        for x in range(820, 1500, 46):
            d.line([(x, 520), (x + 24, 520)], fill=white(200), width=6)
        for x, y, s, a in [(1030, 230, 200, 240), (1250, 300, 140, 215), (1160, 120, 110, 190)]:
            d.rounded_rectangle([x, y, x + s, y + s], radius=16, fill=white(a))
            d.line([(x + s / 2, y), (x + s / 2, y + s)], fill=(*c1, 120), width=8)
        d.ellipse([1440, 480, 1500, 540], fill=(255, 152, 0, 255))
    else:  # storefront with an awning
        d.rounded_rectangle([1040, 200, 1440, 500], radius=24, fill=white(235))
        for i in range(5):
            colour = (236, 64, 122, 255) if i % 2 == 0 else (255, 255, 255, 255)
            d.rectangle([1020 + i * 88, 150, 1020 + (i + 1) * 88, 230], fill=colour)
        d.rounded_rectangle([1200, 330, 1290, 500], radius=10, fill=(*c1, 255))
        d.rounded_rectangle([1080, 300, 1170, 390], radius=10, fill=(0, 169, 192, 255))
        d.rounded_rectangle([1320, 300, 1410, 390], radius=10, fill=(0, 169, 192, 255))
    img = Image.alpha_composite(img, layer).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=86)
    return ContentFile(buf.getvalue())


DEMO_BANNERS = [
    ("shop", "New on Wanzam", "Everything you need, from sellers you can trust.",
     "Thousands of products from local stores, delivered to your door. Pay with Mobile Money, card or cash.",
     "Start shopping", "/shop/", "Sell with us", "/sell/"),
    ("flash", "Flash sale", "Big price cuts, only for a short time.",
     "Limited stock at these prices. When it's gone, it's gone.", "Shop the flash sale", "/shop/?flash=1", "", ""),
    ("parcels", "Wanzam Parcels", "Send a parcel anywhere in Ghana.",
     "Doorstep pickup, live tracking and SMS updates for you and the receiver.",
     "Send a parcel", "/parcels/send/", "Track a parcel", "/parcels/track/"),
    ("sell", "Sell on Wanzam", "Open your store in minutes.",
     "Reach customers across Ghana. We handle payments and delivery, you focus on your products.",
     "Start selling", "/sell/", "", ""),
]


def seed_banners():
    """Four demo slides for the home page (only if there are no banners yet)."""
    if Banner.objects.exists():
        return 0
    for i, (theme, eyebrow, title, subtitle, b1, u1, b2, u2) in enumerate(DEMO_BANNERS):
        banner = Banner(eyebrow=eyebrow, title=title, subtitle=subtitle, button_text=b1, button_url=u1,
                        second_button_text=b2, second_button_url=u2, sort_order=(i + 1) * 10)
        banner.image.save(f"demo-banner-{theme}.jpg", banner_image(theme), save=False)
        banner.save()
    return len(DEMO_BANNERS)


DEMO_PHONES = [  # fictional numbers
    ("Customer care", "+1 555 0100", True),
    ("Orders & delivery", "+1 555 0102", False),
    ("Sellers", "+1 555 0103", True),
    ("Wanzam Parcels", "+1 555 0104", False),
]


def seed_contact_phones():
    """Demo contact numbers for the phone carousel (only if there are none yet)."""
    site, _ = SiteSettings.objects.get_or_create(pk=1)
    if site.phones.exists():
        return 0
    for i, (label, number, whatsapp) in enumerate(DEMO_PHONES):
        ContactPhone.objects.create(settings=site, label=label, number=number, is_whatsapp=whatsapp, sort_order=(i + 1) * 10)
    return len(DEMO_PHONES)


class Command(BaseCommand):
    help = "Create demo categories, stores, products and accounts."

    @transaction.atomic
    def handle(self, *args, **options):
        cats = {}
        for i, (top, children) in enumerate(CATEGORIES.items()):
            parent, _ = Category.objects.get_or_create(name=top, parent=None, defaults={"sort_order": i})
            cats[top] = parent
            for child in children:
                cats[child], _ = Category.objects.get_or_create(name=child, parent=parent)

        stores = []
        for name, tagline, city, email in STORES:
            owner, created = User.objects.get_or_create(
                email=email, defaults={"first_name": name.split()[0], "last_name": "Vendor"}
            )
            if created:
                owner.set_password(DEMO_PASSWORD)
                owner.save()
            store, _ = Store.objects.get_or_create(owner=owner, defaults={
                "name": name, "tagline": tagline, "city": city, "email": email,
                "phone": f"+1 555 01{11 + STORES.index((name, tagline, city, email))}",  # fictional
                "status": Store.Status.APPROVED,
                "description": f"{name} is a verified seller on Wanzam based in {city}. {tagline}.",
            })
            stores.append(store)

        made = 0
        for idx, (s, cat, name, price, before, stock, short) in enumerate(PRODUCTS):
            category = cats[cat]
            top = category.parent.name if category.parent_id else category.name
            if Product.objects.filter(name=name, store=stores[s]).exists():
                continue
            product = Product(
                store=stores[s], category=category, name=name, price=Decimal(price),
                compare_at_price=Decimal(before) if before else None, stock=stock,
                short_description=short, is_featured=idx % 3 == 0,
                description=f"{short}\n\nSold and shipped by {stores[s].name}. Questions? Contact us with your order number.",
            )
            product.image.save(f"demo-{idx + 1}.jpg", product_image(name, top, idx), save=False)
            product.save()
            made += 1

        customer, created = User.objects.get_or_create(
            email="customer@wanzam.com", defaults={"first_name": "Ama", "last_name": "Mensah", "phone": "+1 555 0101"}
        )
        if created:
            customer.set_password(DEMO_PASSWORD)
            customer.save()
        for product, rating, text in [
            (Product.objects.filter(name__startswith="Pulse").first(), 5, "Great sound for the price."),
            (Product.objects.filter(name__startswith="Raw Shea").first(), 4, "Very rich, a little goes a long way."),
        ]:
            if product:
                Review.objects.get_or_create(product=product, user=customer, defaults={"rating": rating, "comment": text})

        parcels_made = self.seed_parcels(customer)
        flash_made = self.seed_flash_sales()
        banners_made = seed_banners()
        seed_contact_phones()
        seed_delivery_and_coupons()
        seed_options()

        self.stdout.write(self.style.SUCCESS(
            f"Demo data ready: {len(stores)} stores, {made} new products, {parcels_made} new parcels, "
            f"{flash_made} new flash sales, {banners_made} new banners.\n"
            f"Demo logins (password: {DEMO_PASSWORD}):\n"
            f"  customer@wanzam.com (shopper)\n"
            + "".join(f"  {e} (vendor: {n})\n" for n, _, _, e in STORES)
            + "  rider@wanzam.com (delivery rider)\n"
            + "Create an admin with: python manage.py createsuperuser\n"
            + "After the demo, remove it all with: python manage.py remove_demo (preview), then add --yes"
        ))

    def seed_flash_sales(self):
        """A two-day flash sale on a few in-stock products (only if none is running or planned)."""
        now = timezone.now()
        if FlashSale.objects.filter(is_active=True, ends_at__gt=now).exists():
            return 0
        picks = Product.objects.visible().filter(stock__gte=10).order_by("pk")[:5]
        for i, product in enumerate(picks):
            off = Decimal(["0.70", "0.75", "0.80", "0.65", "0.85"][i])
            FlashSale.objects.create(
                product=product, sale_price=(product.price * off).quantize(Decimal("1")),
                starts_at=now, ends_at=now + timedelta(days=2, hours=i),
                quantity=min(product.stock, 10 + i * 3),
            )
        return len(picks)

    def seed_parcels(self, customer):
        """Drop-off hubs, a rider and a few parcels at different stages, so the dispatch desk has something in it."""
        hubs = {}
        for name, city, region, address, phone in HUBS:
            hubs[city], _ = Hub.objects.get_or_create(
                name=name, defaults={"city": city, "region": region, "address": address, "phone": phone}
            )
        rider_user, created = User.objects.get_or_create(
            email="rider@wanzam.com", defaults={"first_name": "Kwame", "last_name": "Rider", "phone": "+1 555 0161"}
        )
        if created:
            rider_user.set_password(DEMO_PASSWORD)
            rider_user.save()
        rider, _ = Rider.objects.get_or_create(user=rider_user, defaults={"city": "Accra", "vehicle": "Motorbike (demo)"})
        if Parcel.objects.filter(sender=customer).exists():
            return 0

        S = Parcel.Status
        base = dict(sender_name="Ama Mensah", sender_phone="+1 555 0101", sender_email=customer.email,
                    pickup_city="Accra", pickup_region="Greater Accra", pickup_address="7 Ring Road East, Osu")
        demos = [
            (dict(receiver_name="Kofi Boateng", receiver_phone="+1 555 0171", delivery_address="22 Prempeh II Street",
                  delivery_city="Kumasi", delivery_region="Ashanti", description="Birthday gift (books)", size="small",
                  weight_kg=Decimal("1.5"), pickup_method="dropoff", dropoff_hub=hubs["Accra"],
                  payment_method="cash_sender"),
             []),
            (dict(receiver_name="Efua Owusu", receiver_phone="+1 555 0172",
                  delivery_address="Community 11, near the post office", delivery_city="Tema",
                  delivery_region="Greater Accra", description="Documents", size="document",
                  weight_kg=Decimal("0.3"), pickup_method="pickup", payment_method="cash_receiver"),
             [(S.PICKED_UP, "Accra"), (S.OUT_FOR_DELIVERY, "Tema")]),
            (dict(receiver_name="Yaw Mahama", receiver_phone="+1 555 0173", delivery_address="Lamashegu, behind the clinic",
                  delivery_city="Tamale", delivery_region="Northern", description="Kente cloth", size="medium",
                  weight_kg=Decimal("2.5"), insured=True, declared_value=Decimal("800"),
                  pickup_method="pickup", payment_method="cash_sender"),
             [(S.PICKED_UP, "Accra"), (S.IN_TRANSIT, "Kintampo"), (S.OUT_FOR_DELIVERY, "Tamale"),
              (S.DELIVERED, "Tamale")]),
        ]
        for details, steps in demos:
            parcel = parcel_services.book(Parcel(**{**base, **details}), by=customer)
            if steps:
                parcel_services.assign(parcel, rider, by=rider_user)
            for status, place in steps:
                parcel = parcel_services.advance(
                    parcel, status, by=rider_user, location=place, rider=rider,
                    received_by="Yaw Mahama" if status == S.DELIVERED else "",
                )
        return len(demos)


DELIVERY_RATES = [  # region, fee, free from (None = site default), usual time
    ("Greater Accra", "15.00", None, "1-2 days"),
    ("Ashanti", "25.00", None, "2-3 days"),
    ("Central", "25.00", None, "2-3 days"),
    ("Eastern", "25.00", None, "2-3 days"),
    ("Volta", "30.00", None, "2-4 days"),
    ("Western", "30.00", None, "2-4 days"),
    ("Northern", "40.00", "800.00", "3-5 days"),
    ("Upper East", "45.00", "800.00", "4-6 days"),
    ("Upper West", "45.00", "800.00", "4-6 days"),
]


def seed_options():
    """Sizes for two fashion products, so the option picker can be tried."""
    from catalog.models import ProductVariant

    for name, label, options in [
        ("Kente Accent Shirt", "Size", [("S", None, 6), ("M", None, 8), ("L", None, 7), ("XL", "235.00", 4)]),
        ("Leather Sandals", "Size", [("40", None, 5), ("41", None, 6), ("42", None, 5), ("43", None, 0)]),
    ]:
        product = Product.objects.filter(name=name).first()
        if not product or product.variants.exists():
            continue
        product.variant_label = label
        product.save(update_fields=["variant_label"])
        for i, (opt, price, stock) in enumerate(options):
            ProductVariant.objects.create(product=product, name=opt, stock=stock, sort_order=i,
                                          price=Decimal(price) if price else None)


def seed_delivery_and_coupons():
    from orders.models import Coupon, DeliveryRate

    for region, fee, free_over, eta in DELIVERY_RATES:
        DeliveryRate.objects.get_or_create(region=region, defaults={
            "fee": Decimal(fee), "free_over": Decimal(free_over) if free_over else None, "estimate": eta,
        })
    Coupon.objects.get_or_create(code="WELCOME10", defaults={
        "kind": Coupon.Kind.PERCENT, "value": Decimal("10"), "max_discount": Decimal("50"),
        "first_order_only": True, "description": "10% off your first order (up to 50 cedis)",
    })
    Coupon.objects.get_or_create(code="FREESHIP", defaults={
        "kind": Coupon.Kind.FREE_DELIVERY, "min_subtotal": Decimal("100"), "max_uses_per_customer": None,
        "description": "Free delivery on orders over 100 cedis",
    })


HUBS = [  # fictional phone numbers
    ("Accra Central Hub", "Accra", "Greater Accra", "14 Kojo Thompson Road, Adabraka", "+1 555 0151"),
    ("Kumasi Hub", "Kumasi", "Ashanti", "Harper Road, Adum", "+1 555 0152"),
    ("Takoradi Hub", "Takoradi", "Western", "Market Circle", "+1 555 0153"),
    ("Tamale Hub", "Tamale", "Northern", "Hospital Road", "+1 555 0154"),
]

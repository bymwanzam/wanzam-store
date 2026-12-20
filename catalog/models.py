from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Avg
from django.urls import reverse
from django.utils import timezone

from stores.models import Store, unique_slug


class Category(models.Model):
    # Icons shown beside the category in the menu (drawn in templates/partials/icon.html).
    ICONS = [
        ("phone", "Phone"), ("computer", "Computer"), ("tv", "TV / electronics"), ("headphones", "Headphones / audio"),
        ("appliance", "Appliance"), ("home", "Home & kitchen"), ("fashion", "Clothing"), ("shoe", "Shoes"),
        ("beauty", "Beauty"), ("health", "Health"), ("baby", "Baby & kids"), ("grocery", "Groceries"),
        ("sport", "Sports"), ("gaming", "Gaming"), ("car", "Car & motor"), ("book", "Books & stationery"),
        ("jewellery", "Jewellery & watches"), ("tools", "Tools"), ("gift", "Gifts"), ("pet", "Pets"),
        ("store", "Shop"), ("more", "Other"),
    ]
    # Words in a category's name that pick its icon when none is chosen.
    ICON_WORDS = [
        ("phone", ("phone", "tablet", "mobile")), ("computer", ("comput", "laptop", "pc")),
        ("headphones", ("audio", "headphone", "speaker", "sound", "music")), ("gaming", ("gaming", "game", "console", "playstation", "xbox")),
        ("tv", ("electronic", "tv", "television", "camera")), ("appliance", ("appliance", "fridge", "cooker", "blender")),
        ("baby", ("baby", "kid", "child", "toy")), ("shoe", ("shoe", "sneaker", "footwear")),
        ("jewellery", ("jewel", "watch", "accessor")), ("fashion", ("fashion", "cloth", "wear", "dress", "men", "women")),
        ("beauty", ("beauty", "cosmetic", "makeup", "hair", "skin")), ("health", ("health", "pharma", "medic", "wellness")),
        ("grocery", ("grocer", "food", "drink", "supermarket")), ("home", ("home", "kitchen", "furniture", "office")),
        ("sport", ("sport", "fitness", "gym", "outdoor")), ("car", ("car", "auto", "motor", "vehicle")),
        ("book", ("book", "station", "school")), ("tools", ("tool", "hardware", "garden", "diy")),
        ("gift", ("gift",)), ("pet", ("pet", "animal")),
    ]

    name = models.CharField(max_length=80)
    slug = models.SlugField(max_length=60, unique=True, blank=True)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="children")
    description = models.CharField(max_length=200, blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    icon = models.CharField(max_length=20, choices=ICONS, blank=True,
                            help_text="Shown beside the category in the menu. Leave empty to pick one from the name.")

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name_plural = "categories"

    def __str__(self):
        return f"{self.parent} › {self.name}" if self.parent_id else self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(Category, self.name, self.pk)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("catalog:category", args=[self.slug])

    @property
    def menu_icon(self):
        """The chosen icon, else one guessed from the name, else a neutral one."""
        if self.icon:
            return self.icon
        words = self.name.lower().replace("&", " ").replace("/", " ").replace(",", " ").split()
        for icon, stems in self.ICON_WORDS:
            # Short stems ("tv", "car", "men") must be the whole word, so "cardigans" isn't a car.
            if any(w.startswith(stem) if len(stem) >= 4 else w.rstrip("'s") == stem
                   for w in words for stem in stems):
                return icon
        return "more"

    def descendant_ids(self):
        ids, frontier = [self.pk], [self.pk]
        while frontier:
            frontier = list(Category.objects.filter(parent_id__in=frontier).values_list("pk", flat=True))
            ids += frontier
        return ids


class Brand(models.Model):
    """Who makes a product (Samsung, Nike...). Sellers type it; the same name, whatever the capitals, is one brand."""

    name = models.CharField(max_length=60, unique=True)
    slug = models.SlugField(max_length=70, unique=True, blank=True)
    logo = models.ImageField(upload_to="brands/", blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(Brand, self.name, self.pk)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("catalog:product_list") + f"?brand={self.slug}"

    @classmethod
    def for_name(cls, name):
        """The brand with this name (any capitals), created if new. Empty name: no brand."""
        name = " ".join((name or "").split())
        if not name:
            return None
        brand = cls.objects.filter(name__iexact=name).first()
        return brand or cls.objects.create(name=name)


# Where a vendor sells a product: on the website, to walk-in customers at their shop, or both.
SOLD_ONLINE = ("both", "online")
SOLD_IN_STORE = ("both", "in_store")


class ProductQuerySet(models.QuerySet):
    def visible(self):
        """Products customers may see online: listed, sold online, from an approved store."""
        return self.filter(is_active=True, sales_channel__in=SOLD_ONLINE, store__status=Store.Status.APPROVED)

    def for_pos(self):
        """Products the vendor can ring up at their shop."""
        return self.filter(is_active=True, sales_channel__in=SOLD_IN_STORE)


class Product(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="products")
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products")
    brand = models.ForeignKey(Brand, null=True, blank=True, on_delete=models.SET_NULL, related_name="products")
    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=80, unique=True, blank=True)
    short_description = models.CharField(max_length=200, blank=True)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    compare_at_price = models.DecimalField(
        "price before discount", max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="Optional. Shown crossed out when higher than the price.",
    )
    stock = models.PositiveIntegerField(default=0, help_text="With options, this is the total of the options' stock.")
    variant_label = models.CharField(
        "options", max_length=40, blank=True,
        help_text='What customers choose, e.g. "Size", "Colour" or "Size / Colour". Leave empty if there are no options.',
    )
    weight_kg = models.DecimalField(
        "weight (kg)", max_digits=7, decimal_places=2, default=Decimal("0.5"), validators=[MinValueValidator(Decimal("0.01"))],
        help_text="Packed weight of one item, used to work out the delivery fee, e.g. 0.3 for a phone, 12 for a microwave.",
    )
    warranty = models.CharField(max_length=80, blank=True, help_text='Optional, e.g. "1 year warranty". Leave empty if none.')
    barcode = models.CharField(
        max_length=64, blank=True, db_index=True,
        help_text="Optional. The number under the barcode on the item or box, so you can scan it at your point of sale.",
    )
    image = models.ImageField(upload_to="products/", blank=True)
    class Channel(models.TextChoices):
        BOTH = "both", "Online and in my shop"
        ONLINE = "online", "Online only"
        IN_STORE = "in_store", "In my shop only"

    sales_channel = models.CharField(
        "where you sell it", max_length=10, choices=Channel.choices, default=Channel.BOTH,
        help_text="Online: customers order it on the website. In my shop: you sell it to walk-in customers "
                  "with the point of sale. Both share the same stock.",
    )
    is_active = models.BooleanField("listed", default=True)
    is_featured = models.BooleanField(default=False, help_text="Shown on the home page (set by admins).")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ProductQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["is_active", "-created_at"])]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(Product, self.name, self.pk, max_length=80)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("catalog:product_detail", args=[self.slug])

    @property
    def sold_online(self):
        return self.sales_channel in SOLD_ONLINE

    @property
    def sold_in_store(self):
        return self.sales_channel in SOLD_IN_STORE

    @property
    def in_stock(self):
        return self.stock > 0

    # ---- Options (size, colour...) ------------------------------------------------

    @property
    def active_variants(self):
        """Options customers can pick (uses prefetch_related("variants") when present)."""
        return [v for v in self.variants.all() if v.is_active]

    @property
    def has_variants(self):
        """True once the vendor has added options: customers must then pick one (even if all are sold out)."""
        return bool(self.variants.all())

    @property
    def price_from(self):
        """The lowest price when options cost different amounts (for "From ..." on cards), else None."""
        if self.flash_sale:
            return None
        prices = {v.unit_price for v in self.active_variants}
        return min(prices) if len(prices) > 1 else None

    def sync_stock(self):
        """With options, the product's stock is the sum of theirs (listings and filters use it)."""
        if self.variants.exists():
            self.stock = self.variants.filter(is_active=True).aggregate(s=models.Sum("stock"))["s"] or 0
            Product.objects.filter(pk=self.pk).update(stock=self.stock)

    # ---- Prices: a live flash sale beats the normal price --------------------------

    @property
    def flash_sale(self):
        """The flash sale running right now with units left, or None. Cached per object; see FlashSale.attach."""
        if "_flash_sale" not in self.__dict__:
            self._flash_sale = FlashSale.objects.live().filter(product=self).first()
        return self._flash_sale

    @property
    def current_price(self):
        return self.flash_sale.sale_price if self.flash_sale else self.price

    @property
    def was_price(self):
        """The higher price to show crossed out, if any."""
        if self.flash_sale:
            return self.price  # flash discounts are always measured against today's normal price
        return self.compare_at_price if self.compare_at_price and self.compare_at_price > self.price else None

    @property
    def on_sale(self):
        return self.was_price is not None

    @property
    def discount_percent(self):
        if not self.on_sale:
            return 0
        return int(round((1 - self.current_price / self.was_price) * 100))

    def rating(self):
        return self.reviews.aggregate(avg=Avg("rating"))["avg"]


class FlashSaleQuerySet(models.QuerySet):
    def live(self, now=None):
        """Running now, switched on, and not sold out."""
        now = now or timezone.now()
        return self.filter(is_active=True, starts_at__lte=now, ends_at__gt=now, sold__lt=models.F("quantity"))

    def upcoming(self, now=None):
        return self.filter(is_active=True, starts_at__gt=now or timezone.now())


class FlashSale(models.Model):
    """A product sold at a lower price for a limited time and a limited number of units."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="flash_sales")
    sale_price = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    starts_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField()
    quantity = models.PositiveIntegerField("units at this price", validators=[MinValueValidator(1)])
    sold = models.PositiveIntegerField(default=0, help_text="Counted automatically at checkout.")
    is_active = models.BooleanField("switched on", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = FlashSaleQuerySet.as_manager()

    class Meta:
        ordering = ["ends_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(ends_at__gt=models.F("starts_at")), name="flash_sale_ends_after_start"),
        ]

    def __str__(self):
        return f"{self.product} at {self.sale_price}"

    def clean(self):
        if self.ends_at and self.starts_at and self.ends_at <= self.starts_at:
            raise ValidationError({"ends_at": "The sale must end after it starts."})
        if self.product_id and self.sale_price and self.sale_price >= self.product.price:
            raise ValidationError({"sale_price": f"Must be lower than the normal price ({self.product.price})."})
        if self.product_id and self.starts_at and self.ends_at and self.is_active:
            overlap = FlashSale.objects.filter(
                product_id=self.product_id, is_active=True, starts_at__lt=self.ends_at, ends_at__gt=self.starts_at
            ).exclude(pk=self.pk)
            if overlap.exists():
                raise ValidationError("This product already has a flash sale at that time.")

    @property
    def remaining(self):
        return max(0, self.quantity - self.sold)

    @property
    def percent_sold(self):
        return min(100, round(self.sold * 100 / self.quantity)) if self.quantity else 100

    @property
    def percent_off(self):
        return int(round((1 - self.sale_price / self.product.price) * 100))

    @staticmethod
    def attach(products):
        """Look up live sales for many products in one query (instead of one per product card)."""
        products = list(products)
        live = {f.product_id: f for f in FlashSale.objects.live().filter(product__in=products)}
        for p in products:
            p._flash_sale = live.get(p.pk)
            if p._flash_sale:
                p._flash_sale.product = p
        return products


class ProductVariant(models.Model):
    """One option of a product, e.g. "Red / XL", with its own stock and (optionally) its own price."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="variants")
    name = models.CharField(max_length=60, help_text='e.g. "Small", "Red" or "Red / XL".')
    price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                validators=[MinValueValidator(Decimal("0.01"))],
                                help_text="Leave empty to use the product's price.")
    stock = models.PositiveIntegerField(default=0)
    barcode = models.CharField(max_length=64, blank=True, db_index=True)
    is_active = models.BooleanField("available", default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "pk"]
        constraints = [models.UniqueConstraint(fields=["product", "name"], name="unique_option_name_per_product")]

    def __str__(self):
        return f"{self.product.name} - {self.name}"

    @property
    def unit_price(self):
        """Price before any flash sale (a running flash sale covers every option of the product)."""
        return self.price if self.price is not None else self.product.price

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self.product.sync_stock()

    def delete(self, *args, **kwargs):
        product = self.product
        result = super().delete(*args, **kwargs)
        product.sync_stock()
        return result


class ProductImage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="gallery")
    image = models.ImageField(upload_to="products/gallery/")
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "pk"]


class Review(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="reviews")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reviews")
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    title = models.CharField(max_length=80, blank=True)
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["product", "user"], name="one_review_per_user")]

    def __str__(self):
        return f"{self.rating}★ {self.product} by {self.user}"


class WishlistItem(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="wishlist")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="wishlisted_by")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["user", "product"], name="one_wishlist_entry_per_product")]

    def __str__(self):
        return f"{self.user} likes {self.product}"

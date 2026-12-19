import math
import secrets
from collections import namedtuple
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import F
from django.urls import reverse
from django.utils import timezone

CENT = Decimal("0.01")


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


GHANA_REGIONS = [
    "", "Ahafo", "Ashanti", "Bono", "Bono East", "Central", "Eastern", "Greater Accra", "North East",
    "Northern", "Oti", "Savannah", "Upper East", "Upper West", "Volta", "Western", "Western North",
]
REGION_CHOICES = [(r, r) for r in GHANA_REGIONS if r]


def new_order_number():
    return f"WZ-{timezone.now():%y%m%d}-{secrets.token_hex(3).upper()}"


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        SHIPPED = "shipped", "Shipped"
        DELIVERED = "delivered", "Delivered"
        CANCELLED = "cancelled", "Cancelled"

    class PaymentMethod(models.TextChoices):
        COD = "cod", "Cash on delivery"
        ONLINE = "online", "Mobile Money / card"

    class PaymentStatus(models.TextChoices):
        UNPAID = "unpaid", "Unpaid"
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"
        REFUNDED = "refunded", "Refunded"

    number = models.CharField(max_length=20, unique=True, default=new_order_number, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="orders")
    full_name = models.CharField(max_length=120)
    email = models.EmailField()
    phone = models.CharField(max_length=30)
    address = models.CharField("street address", max_length=200)
    city = models.CharField(max_length=80)
    region = models.CharField(max_length=80, blank=True)
    pickup_station = models.ForeignKey(
        "parcels.Hub", null=True, blank=True, on_delete=models.PROTECT, related_name="orders",
        help_text="The customer collects the order here instead of home delivery.",
    )
    notes = models.TextField(blank=True)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    coupon = models.ForeignKey("Coupon", null=True, blank=True, on_delete=models.SET_NULL, related_name="orders")
    coupon_code = models.CharField(max_length=30, blank=True, help_text="As typed at checkout, kept if the coupon is deleted.")
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0,
                                   help_text="Taken off by the coupon (items and/or delivery). Paid by the marketplace.")
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    payment_method = models.CharField(max_length=12, choices=PaymentMethod.choices, default=PaymentMethod.COD)
    payment_status = models.CharField(max_length=12, choices=PaymentStatus.choices, default=PaymentStatus.UNPAID)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.number

    def get_absolute_url(self):
        return reverse("orders:detail", args=[self.number])

    @property
    def is_paid(self):
        return self.payment_status == self.PaymentStatus.PAID

    @property
    def can_cancel(self):
        """Customers may cancel until a vendor starts working on it, and only if not paid online."""
        return self.status == self.Status.PENDING and not self.is_paid

    @property
    def awaiting_online_payment(self):
        return (
            self.payment_method == self.PaymentMethod.ONLINE
            and not self.is_paid
            and self.status != self.Status.CANCELLED
        )

    def mark_paid(self):
        if self.is_paid:
            return False
        self.payment_status = self.PaymentStatus.PAID
        self.paid_at = timezone.now()
        self.save(update_fields=["payment_status", "paid_at", "updated_at"])
        return True

    @property
    def has_paid_out_items(self):
        return self.items.filter(payout__isnull=False).exists()

    @transaction.atomic
    def cancel(self):
        """Cancel the whole order and put the stock back."""
        if self.status == self.Status.CANCELLED:
            return
        if self.has_paid_out_items:
            raise ValueError(f"Order {self.number} has items the vendor was already paid for; refund it by hand.")
        for item in self.items.select_related("product", "variant"):
            if item.status != OrderItem.Status.CANCELLED:
                item.restock()
                item.release_flash_units()
            item.status = OrderItem.Status.CANCELLED
            item.save(update_fields=["status"])
        self.status = self.Status.CANCELLED
        self.save(update_fields=["status", "updated_at"])

    def refresh_status(self):
        """Derive the order status from the vendors' item statuses."""
        statuses = set(self.items.values_list("status", flat=True))
        S, I = self.Status, OrderItem.Status
        live = statuses - {I.CANCELLED}
        if not live:
            new = S.CANCELLED
        elif live == {I.DELIVERED}:
            new = S.DELIVERED
        elif live <= {I.SHIPPED, I.DELIVERED}:
            new = S.SHIPPED
        elif live == {I.PENDING}:
            new = S.PENDING
        else:
            new = S.PROCESSING
        if new != self.status:
            self.status = new
            self.save(update_fields=["status", "updated_at"])


class OrderItem(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        SHIPPED = "shipped", "Shipped"
        DELIVERED = "delivered", "Delivered"
        CANCELLED = "cancelled", "Cancelled"

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey("catalog.Product", null=True, on_delete=models.SET_NULL, related_name="order_items")
    store = models.ForeignKey("stores.Store", null=True, on_delete=models.SET_NULL, related_name="order_items")
    # Snapshot of what was bought, so later product edits don't change past orders.
    product_name = models.CharField(max_length=150)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    quantity = models.PositiveIntegerField()
    line_total = models.DecimalField(max_digits=12, decimal_places=2)
    commission = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    flash_sale = models.ForeignKey("catalog.FlashSale", null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="order_items", help_text="Bought at this flash sale's price.")
    variant = models.ForeignKey("catalog.ProductVariant", null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="order_items")
    delivered_at = models.DateTimeField(null=True, blank=True)
    payout = models.ForeignKey("stores.Payout", null=True, blank=True, on_delete=models.PROTECT,
                               related_name="items", help_text="The payout that paid the vendor for this item.")
    seller_cancelled = models.BooleanField(
        default=False, help_text="The seller cancelled it (counts towards their cancellation rate on product pages).",
    )

    def __str__(self):
        return f"{self.quantity} × {self.product_name}"

    def restock(self):
        """Put this item's units back on the shelf (product total and the option bought)."""
        if self.product_id:
            type(self.product).objects.filter(pk=self.product_id).update(stock=F("stock") + self.quantity)
        if self.variant_id:
            type(self.variant).objects.filter(pk=self.variant_id).update(stock=F("stock") + self.quantity)

    def release_flash_units(self):
        """Give cancelled units back to the flash sale so someone else can buy them at that price."""
        if self.flash_sale_id:
            type(self.flash_sale).objects.filter(pk=self.flash_sale_id, sold__gte=self.quantity).update(
                sold=F("sold") - self.quantity
            )

    @property
    def vendor_earning(self):
        return self.line_total - self.commission

    # Vendors move items forward only; cancelling is possible until shipped.
    NEXT_STATUSES = {
        Status.PENDING: [Status.PROCESSING, Status.CANCELLED],
        Status.PROCESSING: [Status.SHIPPED, Status.CANCELLED],
        Status.SHIPPED: [Status.DELIVERED],
        Status.DELIVERED: [],
        Status.CANCELLED: [],
    }

    def allowed_next(self):
        return self.NEXT_STATUSES.get(self.status, [])

    @transaction.atomic
    def set_status(self, new_status):
        if new_status not in self.allowed_next():
            raise ValueError(f"Cannot move from {self.status} to {new_status}.")
        if new_status == self.Status.CANCELLED:
            self.restock()
            self.release_flash_units()
        self.status = new_status
        fields = ["status"]
        if new_status == self.Status.CANCELLED:
            self.seller_cancelled = True
            fields.append("seller_cancelled")
        if new_status == self.Status.DELIVERED:
            self.delivered_at = timezone.now()
            fields.append("delivered_at")
        self.save(update_fields=fields)
        self.order.refresh_status()


# ---- Delivery fees by region ---------------------------------------------------------

class Rate(namedtuple("Rate", "fee free_over estimate included_kg per_extra_kg")):
    """One region's prices. The fee covers `included_kg`; each kg (or part of one) above that adds `per_extra_kg`."""

    def fee_for(self, weight_kg):
        extra = max(Decimal(weight_kg or 0) - self.included_kg, Decimal(0))
        return money(self.fee + self.per_extra_kg * math.ceil(extra))

    def as_list(self):
        """For page scripts: [fee, free from, delivery time, kg included, per extra kg]."""
        return [str(self.fee), str(self.free_over), self.estimate, str(self.included_kg), str(self.per_extra_kg)]


class DeliveryRate(models.Model):
    """Delivery prices for one region, by weight. Regions without a row use the SHIPPING_* settings."""

    region = models.CharField(max_length=80, unique=True, choices=REGION_CHOICES)
    fee = models.DecimalField("base fee", max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0"))],
                              help_text="Charged for an order up to the included weight.")
    included_kg = models.DecimalField(
        "kg included", max_digits=6, decimal_places=2, default=Decimal("2"), validators=[MinValueValidator(Decimal("0"))],
        help_text="How much an order may weigh for the base fee.",
    )
    per_extra_kg = models.DecimalField(
        "per extra kg", max_digits=8, decimal_places=2, default=Decimal("5"), validators=[MinValueValidator(Decimal("0"))],
        help_text="Added for each kg (or part of a kg) above the included weight.",
    )
    free_over = models.DecimalField(
        "free delivery from", max_digits=12, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0"))],
        help_text="Orders of at least this much (before delivery) are delivered free. Empty = the site default.",
    )
    estimate = models.CharField("delivery time", max_length=60, blank=True, help_text='Shown at checkout, e.g. "1-2 days".')

    class Meta:
        ordering = ["region"]

    def __str__(self):
        return f"{self.region}: {self.fee}"

    @staticmethod
    def default_fee():
        return Decimal(settings.SHIPPING_FLAT_FEE)

    @staticmethod
    def default_free_over():
        return Decimal(settings.FREE_SHIPPING_OVER)

    @classmethod
    def default_rate(cls):
        return Rate(cls.default_fee(), cls.default_free_over(), "",
                    Decimal(settings.SHIPPING_INCLUDED_KG), Decimal(settings.SHIPPING_PER_EXTRA_KG))

    def as_rate(self):
        free_over = self.free_over if self.free_over is not None else self.default_free_over()
        return Rate(self.fee, free_over, self.estimate, self.included_kg, self.per_extra_kg)

    @classmethod
    def rate_for(cls, region=None):
        row = cls.objects.filter(region=region).first() if region else None
        return row.as_rate() if row else cls.default_rate()

    @classmethod
    def table(cls):
        """{region: Rate} for every region, including those using the defaults."""
        rows = {r.region: r for r in cls.objects.all()}
        default = cls.default_rate()
        return {region: rows[region].as_rate() if region in rows else default for region, _ in REGION_CHOICES}

    @classmethod
    def script_rates(cls):
        """Every region's prices for the page scripts that show the fee as the region changes."""
        return {"rates": {r: rate.as_list() for r, rate in cls.table().items()}, "default": cls.default_rate().as_list()}

    @classmethod
    def shipping_for(cls, subtotal, region=None, weight_kg=0, station=None):
        """Delivery fee for an order of `subtotal` weighing `weight_kg` to `region` (unknown region: the defaults).

        `station`: the pickup station the customer collects from: its region's fee, less the station's discount.
        """
        if subtotal <= 0:
            return Decimal("0.00")
        if station is not None:
            region = station.region
        rate = cls.rate_for(region)
        if subtotal >= rate.free_over:
            return Decimal("0.00")
        fee = rate.fee_for(weight_kg)
        if station is not None:
            fee = max(fee - station.pickup_discount, Decimal("0.00"))
        return money(fee)


# ---- Coupons -----------------------------------------------------------------------

class CouponError(Exception):
    MIN_SPEND = "min_spend"  # the only reason that goes away by itself (when more is added to the cart)

    def __init__(self, message, reason=""):
        super().__init__(message)
        self.reason = reason


class CouponQuerySet(models.QuerySet):
    def by_code(self, code):
        return self.filter(code=Coupon.clean_code(code)).first() if code else None


class Coupon(models.Model):
    """A discount code. The marketplace pays for the discount: vendors still earn their full share."""

    class Kind(models.TextChoices):
        PERCENT = "percent", "Percent off items"
        AMOUNT = "amount", "Amount off items"
        FREE_DELIVERY = "free_delivery", "Free delivery"

    code = models.CharField(max_length=30, unique=True, help_text="Letters and numbers, e.g. WELCOME10. Not case-sensitive.")
    description = models.CharField(max_length=120, blank=True, help_text='Shown to the customer, e.g. "10% off your first order".')
    kind = models.CharField(max_length=15, choices=Kind.choices, default=Kind.PERCENT)
    value = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(Decimal("0"))],
        help_text="Percent (e.g. 10) or amount in cedis (e.g. 25). Not used for free delivery.",
    )
    max_discount = models.DecimalField(
        "largest discount", max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0.01"))], help_text="Optional cap for percent coupons.",
    )
    min_subtotal = models.DecimalField(
        "minimum spend", max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(Decimal("0"))],
        help_text="Items total (before delivery) needed to use it.",
    )
    starts_at = models.DateTimeField("valid from", default=timezone.now)
    ends_at = models.DateTimeField("valid until", null=True, blank=True, help_text="Empty = no end date.")
    max_uses = models.PositiveIntegerField("total uses", null=True, blank=True, help_text="Empty = unlimited.")
    max_uses_per_customer = models.PositiveIntegerField(
        "uses per customer", null=True, blank=True, default=1, validators=[MinValueValidator(1)],
        help_text="Empty = unlimited.",
    )
    first_order_only = models.BooleanField(default=False, help_text="Only for customers who have never ordered.")
    is_active = models.BooleanField("switched on", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = CouponQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.code

    @staticmethod
    def clean_code(code):
        return "".join((code or "").split()).upper()

    def save(self, *args, **kwargs):
        self.code = self.clean_code(self.code)
        super().save(*args, **kwargs)

    def clean(self):
        self.code = self.clean_code(self.code)
        if self.kind == self.Kind.PERCENT and not (Decimal("0") < self.value <= Decimal("100")):
            raise ValidationError({"value": "Enter a percent between 1 and 100."})
        if self.kind == self.Kind.AMOUNT and self.value <= 0:
            raise ValidationError({"value": "Enter the amount to take off."})
        if self.ends_at and self.starts_at and self.ends_at <= self.starts_at:
            raise ValidationError({"ends_at": "Must be after the start."})
        if self.code and Coupon.objects.filter(code=self.code).exclude(pk=self.pk).exists():
            raise ValidationError({"code": "A coupon with this code already exists."})

    def summary(self):
        if self.description:
            return self.description
        if self.kind == self.Kind.PERCENT:
            return f"{self.value.normalize():f}% off items"
        if self.kind == self.Kind.AMOUNT:
            return f"{settings.CURRENCY_SYMBOL} {self.value:,.2f} off items"
        return "Free delivery"

    def live_orders(self):
        return self.orders.exclude(status=Order.Status.CANCELLED)

    @property
    def times_used(self):
        return self.live_orders().count()

    def check_usable(self, subtotal, user=None, now=None):
        """Raise CouponError with a customer-friendly reason if this coupon can't be used on this order.

        The per-customer and first-order checks only run when `user` is known (at checkout).
        """
        now = now or timezone.now()
        if not self.is_active or self.starts_at > now:
            raise CouponError(f"The code {self.code} isn't valid.")
        if self.ends_at and self.ends_at <= now:
            raise CouponError(f"The code {self.code} has expired.")
        if self.max_uses is not None and self.times_used >= self.max_uses:
            raise CouponError(f"The code {self.code} has been fully used.")
        if subtotal < self.min_subtotal:
            raise CouponError(
                f"Spend at least {settings.CURRENCY_SYMBOL} {self.min_subtotal:,.2f} on items to use {self.code}.",
                reason=CouponError.MIN_SPEND,
            )
        if user is not None and user.is_authenticated:
            if self.first_order_only and user.orders.exclude(status=Order.Status.CANCELLED).exists():
                raise CouponError(f"The code {self.code} is for first orders only.")
            if self.max_uses_per_customer is not None and \
                    self.live_orders().filter(user=user).count() >= self.max_uses_per_customer:
                raise CouponError(f"You've already used the code {self.code}.")

    def discount_for(self, subtotal, shipping):
        """Money taken off: never more than the items (or the delivery fee, for free delivery)."""
        if self.kind == self.Kind.FREE_DELIVERY:
            return money(shipping)
        if self.kind == self.Kind.PERCENT:
            amount = money(subtotal * self.value / 100)
            if self.max_discount is not None:
                amount = min(amount, self.max_discount)
        else:
            amount = self.value
        return money(min(amount, subtotal))

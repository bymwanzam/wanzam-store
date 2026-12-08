import secrets
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import models, transaction
from django.db.models import F
from django.urls import reverse
from django.utils import timezone

CENT = Decimal("0.01")


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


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
    notes = models.TextField(blank=True)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping = models.DecimalField(max_digits=10, decimal_places=2, default=0)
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

    @transaction.atomic
    def cancel(self):
        """Cancel the whole order and put the stock back."""
        if self.status == self.Status.CANCELLED:
            return
        for item in self.items.select_related("product"):
            if item.status != OrderItem.Status.CANCELLED and item.product_id:
                type(item.product).objects.filter(pk=item.product_id).update(stock=F("stock") + item.quantity)
            if item.status != OrderItem.Status.CANCELLED:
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

    def __str__(self):
        return f"{self.quantity} × {self.product_name}"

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
        if new_status == self.Status.CANCELLED and self.product_id:
            type(self.product).objects.filter(pk=self.product_id).update(stock=F("stock") + self.quantity)
        if new_status == self.Status.CANCELLED:
            self.release_flash_units()
        self.status = new_status
        self.save(update_fields=["status"])
        self.order.refresh_status()

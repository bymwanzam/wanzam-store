import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.urls import reverse
from django.utils.text import slugify


def unique_slug(model, value, instance_pk=None, field="slug", max_length=60):
    base = slugify(value)[:max_length].strip("-") or "item"
    slug, n = base, 2
    qs = model.objects.all()
    if instance_pk:
        qs = qs.exclude(pk=instance_pk)
    while qs.filter(**{field: slug}).exists():
        suffix = f"-{n}"
        slug = f"{base[: max_length - len(suffix)]}{suffix}"
        n += 1
    return slug


class Store(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending review"
        APPROVED = "approved", "Approved"
        SUSPENDED = "suspended", "Suspended"

    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="store")
    name = models.CharField(max_length=80, unique=True)
    slug = models.SlugField(max_length=60, unique=True, blank=True)
    tagline = models.CharField(max_length=140, blank=True)
    description = models.TextField(blank=True)
    logo = models.ImageField(upload_to="stores/logos/", blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    city = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    # Where the marketplace sends this store's earnings (set by the vendor in store settings).
    class PayoutMethod(models.TextChoices):
        MOMO = "momo", "Mobile Money"
        BANK = "bank", "Bank transfer"

    class MomoNetwork(models.TextChoices):
        MTN = "mtn", "MTN MoMo"
        TELECEL = "telecel", "Telecel Cash"
        AT = "at", "AT Money"

    payout_method = models.CharField("get paid by", max_length=8, choices=PayoutMethod.choices, blank=True)
    momo_network = models.CharField("Mobile Money network", max_length=10, choices=MomoNetwork.choices, blank=True)
    bank_name = models.CharField("bank and branch", max_length=100, blank=True)
    account_name = models.CharField("account name", max_length=100, blank=True,
                                    help_text="The name registered on the Mobile Money wallet or bank account.")
    account_number = models.CharField("Mobile Money number or account number", max_length=40, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(Store, self.name, self.pk)
        super().save(*args, **kwargs)

    @property
    def is_approved(self):
        return self.status == self.Status.APPROVED

    @property
    def initials(self):
        return "".join(w[0] for w in self.name.split()[:2]).upper()

    def get_absolute_url(self):
        return reverse("catalog:store_detail", args=[self.slug])

    @property
    def payout_details(self):
        """One line for staff, e.g. "MTN MoMo 0241234567 (Ama Mensah)". Empty until the vendor fills it in."""
        if not (self.payout_method and self.account_number):
            return ""
        where = self.get_momo_network_display() if self.payout_method == self.PayoutMethod.MOMO else self.bank_name
        name = f" ({self.account_name})" if self.account_name else ""
        return f"{where} {self.account_number}{name}".strip()


class Payout(models.Model):
    """Money the marketplace sent to a vendor, covering a fixed set of delivered order items.

    Recorded by staff after paying by Mobile Money or bank; the site doesn't move the money itself.
    """

    class Method(models.TextChoices):
        MOMO = "momo", "Mobile Money"
        BANK = "bank", "Bank transfer"
        CASH = "cash", "Cash"
        OTHER = "other", "Other"

    store = models.ForeignKey(Store, on_delete=models.PROTECT, related_name="payouts")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method = models.CharField(max_length=8, choices=Method.choices)
    paid_to = models.CharField(max_length=200, blank=True, help_text="The vendor's payout details at the time.")
    reference = models.CharField(max_length=80, help_text="Mobile Money transaction ID or bank reference.")
    note = models.CharField(max_length=200, blank=True)
    paid_at = models.DateTimeField(default=timezone.now)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-paid_at", "-pk"]

    def __str__(self):
        return f"{self.store} {self.amount} ({self.paid_at:%d %b %Y})"

    def get_absolute_url(self):
        return reverse("stores:payout_detail", args=[self.pk])


class StoreFollow(models.Model):
    """A customer following a store (shown as the store's follower count)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="followed_stores")
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="followers")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["user", "store"], name="one_follow_per_store")]

    def __str__(self):
        return f"{self.user} follows {self.store}"


def new_sale_number():
    return f"POS-{timezone.now():%y%m%d}-{secrets.token_hex(3).upper()}"


class PosSale(models.Model):
    """A sale the vendor rang up at their own shop (walk-in customer, point of sale).

    Takes stock off the same products as online orders, but the vendor keeps the money:
    there is no commission and it never counts towards payouts.
    """

    class PaymentMethod(models.TextChoices):
        CASH = "cash", "Cash"
        MOMO = "momo", "Mobile Money"
        CARD = "card", "Card"

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="pos_sales")
    number = models.CharField(max_length=20, unique=True, default=new_sale_number, editable=False)
    payment_method = models.CharField(max_length=8, choices=PaymentMethod.choices, default=PaymentMethod.CASH)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2)
    amount_tendered = models.DecimalField("cash received", max_digits=12, decimal_places=2, null=True, blank=True)
    reference = models.CharField(max_length=80, blank=True, help_text="Mobile Money transaction ID or card slip number.")
    note = models.CharField(max_length=200, blank=True)
    sold_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="+")
    void_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "in-store sale"

    def __str__(self):
        return self.number

    @property
    def is_voided(self):
        return self.voided_at is not None

    @property
    def change(self):
        if self.amount_tendered is None:
            return None
        return max(self.amount_tendered - self.total, 0)

    def get_absolute_url(self):
        return reverse("stores:pos_receipt", args=[self.number])


class PosSaleItem(models.Model):
    sale = models.ForeignKey(PosSale, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey("catalog.Product", null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="pos_items")
    variant = models.ForeignKey("catalog.ProductVariant", null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="pos_items")
    name = models.CharField(max_length=220)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    quantity = models.PositiveIntegerField()
    line_total = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return f"{self.quantity} x {self.name}"

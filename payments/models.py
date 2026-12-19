from django.db import models


class Payment(models.Model):
    """One online payment attempt (a Paystack transaction) for a shop order or a parcel."""

    class Status(models.TextChoices):
        INITIALIZED = "initialized", "Started"
        SUCCESS = "success", "Successful"
        FAILED = "failed", "Failed"
        ABANDONED = "abandoned", "Abandoned"

    order = models.ForeignKey("orders.Order", null=True, blank=True, on_delete=models.CASCADE, related_name="payments")
    parcel = models.ForeignKey("parcels.Parcel", null=True, blank=True, on_delete=models.CASCADE, related_name="payments")
    provider = models.CharField(max_length=20, default="paystack")
    reference = models.CharField(max_length=60, unique=True, help_text="The Paystack transaction reference.")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.INITIALIZED)
    channel = models.CharField(max_length=30, blank=True, help_text="e.g. card, mobile_money")
    raw_response = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(order__isnull=False, parcel__isnull=True)
                | models.Q(order__isnull=True, parcel__isnull=False),
                name="payment_for_order_or_parcel",
            )
        ]

    @property
    def target(self):
        """The order or parcel being paid for (both have a URL and a total)."""
        return self.order or self.parcel

    def __str__(self):
        return f"{self.reference} ({self.get_status_display()})"

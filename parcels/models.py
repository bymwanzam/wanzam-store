"""Wanzam Parcels: send anything, anywhere in Ghana, whether or not it was bought on Wanzam."""
import os
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone

TRACKING_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L: easy to read out on the phone


def new_tracking_number():
    return "WP" + "".join(secrets.choice(TRACKING_ALPHABET) for _ in range(8))


def proof_upload_to(instance, filename):
    # Random name so proof-of-delivery photos can't be guessed from the URL.
    ext = os.path.splitext(filename)[1].lower()[:5] or ".jpg"
    return f"parcels/proof/{uuid.uuid4().hex}{ext}"


class Route(models.TextChoices):
    SAME_CITY = "same_city", "Within the same town"
    SAME_REGION = "same_region", "Within the same region"
    OTHER_REGION = "other_region", "To another region"


class Rate(models.Model):
    """Price list, editable in the admin. One row per route."""

    route = models.CharField(max_length=20, choices=Route.choices, unique=True)
    base_fee = models.DecimalField(max_digits=8, decimal_places=2, help_text="Price up to the included weight.")
    included_kg = models.DecimalField(max_digits=5, decimal_places=2, default=2)
    per_extra_kg = models.DecimalField(max_digits=8, decimal_places=2, help_text="Added for each kg (or part) above that.")
    eta = models.CharField("delivery time", max_length=60, help_text='Shown to customers, e.g. "1-2 working days".')

    class Meta:
        ordering = ["base_fee"]

    def __str__(self):
        return self.get_route_display()


class Hub(models.Model):
    """A Wanzam office where senders can drop off parcels and, if it's a pickup station, customers collect them."""

    name = models.CharField(max_length=80)
    city = models.CharField(max_length=80)
    region = models.CharField(max_length=80)
    address = models.CharField(max_length=200)
    phone = models.CharField(max_length=30, blank=True)
    opening_hours = models.CharField(max_length=120, default="Mon-Sat, 8am-6pm")
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True,
                                   validators=[MinValueValidator(-90), MaxValueValidator(90)],
                                   help_text="Optional, for the tracking map, e.g. 5.603700. Without it the town centre is used.")
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True,
                                    validators=[MinValueValidator(-180), MaxValueValidator(180)],
                                    help_text="e.g. -0.187000")
    is_active = models.BooleanField(default=True)
    is_pickup_station = models.BooleanField(
        "pickup station", default=False,
        help_text="Customers can choose to collect shop orders and parcels here. Add a station officer to run it.",
    )
    pickup_discount = models.DecimalField(
        "pickup discount", max_digits=8, decimal_places=2, default=0, validators=[MinValueValidator(0)],
        help_text="Taken off the home delivery fee when the customer collects here instead.",
    )

    class Meta:
        ordering = ["region", "city", "name"]

    def __str__(self):
        return f"{self.name} ({self.city})"

    @classmethod
    def stations(cls):
        return cls.objects.filter(is_active=True, is_pickup_station=True)

    @property
    def collect_line(self):
        """One line for texts and order pages: where and when to collect."""
        return f"{self.name}, {self.address}, {self.city} ({self.opening_hours})"


class StationOfficer(models.Model):
    """Runs a pickup station: receives parcels that arrive and hands them to the customers who collect them."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="station_officer")
    hub = models.ForeignKey(Hub, on_delete=models.PROTECT, related_name="officers",
                            limit_choices_to={"is_pickup_station": True}, verbose_name="pickup station")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["hub__name", "user__first_name"]
        verbose_name = "station officer"

    def __str__(self):
        return f"{self.user} ({self.hub.name})"


class Rider(models.Model):
    """A delivery rider. Link to a user account so they can sign in and see their jobs."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="rider")
    city = models.CharField(max_length=80, help_text="Where they mostly work.")
    vehicle = models.CharField(max_length=60, blank=True, help_text="e.g. Motorbike GR-1234-24")
    is_active = models.BooleanField(default=True)
    pay_per_pickup = models.DecimalField(max_digits=8, decimal_places=2, default=5,
                                         help_text="Earned for each parcel they collect.")
    pay_per_delivery = models.DecimalField(max_digits=8, decimal_places=2, default=10,
                                           help_text="Earned for each parcel they deliver.")
    # Live position, sent by the rider's phone while they share it (see the rider page).
    live_latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    live_longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    live_at = models.DateTimeField(null=True, blank=True)

    LIVE_FRESH_MINUTES = 10

    @property
    def live_point(self):
        """(lat, lng) if the rider shared their position in the last few minutes, else None."""
        if self.live_at is None or self.live_latitude is None or self.live_longitude is None:
            return None
        if timezone.now() - self.live_at > timedelta(minutes=self.LIVE_FRESH_MINUTES):
            return None
        return float(self.live_latitude), float(self.live_longitude)

    class Meta:
        ordering = ["user__first_name"]

    def __str__(self):
        return f"{self.user} ({self.city})"


class Parcel(models.Model):
    class Size(models.TextChoices):
        DOCUMENT = "document", "Envelope / documents"
        SMALL = "small", "Small (shoebox)"
        MEDIUM = "medium", "Medium (carton, up to 40 cm)"
        LARGE = "large", "Large (up to 80 cm)"

    # The size sets a minimum charged weight, so bulky but light parcels are priced fairly.
    SIZE_MIN_KG = {Size.DOCUMENT: 0.5, Size.SMALL: 1, Size.MEDIUM: 3, Size.LARGE: 8}

    class PickupMethod(models.TextChoices):
        PICKUP = "pickup", "Pick up from my address"
        DROPOFF = "dropoff", "I'll drop it off at a Wanzam hub"

    class DeliveryMethod(models.TextChoices):
        DOOR = "door", "Deliver to the receiver's address"
        STATION = "station", "Receiver collects it at a pickup station"

    class PaymentMethod(models.TextChoices):
        ONLINE = "online", "Pay now: Mobile Money / card"
        CASH_SENDER = "cash_sender", "Cash when the parcel is collected"
        CASH_RECEIVER = "cash_receiver", "Receiver pays cash on delivery"
        MARKETPLACE = "marketplace", "Covered by the Wanzam order"
        INVOICE = "invoice", "Bill my business account (monthly invoice)"

    class PaymentStatus(models.TextChoices):
        UNPAID = "unpaid", "Unpaid"
        PAID = "paid", "Paid"
        COVERED = "covered", "Covered by order"

    class Status(models.TextChoices):
        AWAITING_PAYMENT = "awaiting_payment", "Awaiting payment"
        BOOKED = "booked", "Booked"
        PICKED_UP = "picked_up", "Picked up"
        IN_TRANSIT = "in_transit", "In transit"
        OUT_FOR_DELIVERY = "out_for_delivery", "Out for delivery"
        AT_STATION = "at_station", "Ready at pickup station"
        DELIVERED = "delivered", "Delivered"
        FAILED_ATTEMPT = "failed_attempt", "Delivery attempt failed"
        RETURNED = "returned", "Returned to sender"
        CANCELLED = "cancelled", "Cancelled"

    S = Status
    # Allowed next steps. Anything else is refused.
    # AT_STATION only for parcels going to a pickup station (checked in services.advance). A seller may drop
    # a booked parcel at that station directly (BOOKED -> AT_STATION).
    NEXT = {
        S.AWAITING_PAYMENT: [S.BOOKED, S.CANCELLED],
        S.BOOKED: [S.PICKED_UP, S.AT_STATION, S.CANCELLED],
        S.PICKED_UP: [S.IN_TRANSIT, S.OUT_FOR_DELIVERY, S.AT_STATION],
        S.IN_TRANSIT: [S.OUT_FOR_DELIVERY, S.AT_STATION],
        S.OUT_FOR_DELIVERY: [S.DELIVERED, S.FAILED_ATTEMPT, S.AT_STATION],
        S.FAILED_ATTEMPT: [S.OUT_FOR_DELIVERY, S.RETURNED],
        S.AT_STATION: [S.DELIVERED, S.RETURNED],
        S.DELIVERED: [],
        S.RETURNED: [],
        S.CANCELLED: [],
    }
    ACTIVE = [S.BOOKED, S.PICKED_UP, S.IN_TRANSIT, S.OUT_FOR_DELIVERY, S.FAILED_ATTEMPT, S.AT_STATION]
    FINISHED = [S.DELIVERED, S.RETURNED, S.CANCELLED]

    tracking_number = models.CharField(max_length=12, unique=True, default=new_tracking_number, editable=False)
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="parcels")

    # Link to the shop, when a vendor ships a Wanzam order with Wanzam Parcels.
    order = models.ForeignKey("orders.Order", null=True, blank=True, on_delete=models.SET_NULL, related_name="parcels")
    store = models.ForeignKey("stores.Store", null=True, blank=True, on_delete=models.SET_NULL, related_name="parcels")
    order_items = models.ManyToManyField("orders.OrderItem", blank=True, related_name="parcels")

    sender_name = models.CharField(max_length=120)
    sender_phone = models.CharField(max_length=30)
    sender_email = models.EmailField(blank=True)
    pickup_method = models.CharField(max_length=10, choices=PickupMethod.choices, default=PickupMethod.PICKUP)
    dropoff_hub = models.ForeignKey(Hub, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    pickup_address = models.CharField(max_length=200, blank=True)
    pickup_city = models.CharField(max_length=80)
    pickup_region = models.CharField(max_length=80)

    receiver_name = models.CharField(max_length=120)
    receiver_phone = models.CharField(max_length=30)
    receiver_email = models.EmailField(blank=True)
    delivery_address = models.CharField(max_length=200)
    delivery_city = models.CharField(max_length=80)
    delivery_region = models.CharField(max_length=80)
    delivery_method = models.CharField(max_length=10, choices=DeliveryMethod.choices, default=DeliveryMethod.DOOR)
    delivery_hub = models.ForeignKey(Hub, null=True, blank=True, on_delete=models.PROTECT, related_name="incoming",
                                     verbose_name="pickup station", help_text="Where the receiver collects it.")

    description = models.CharField("what's inside", max_length=200)
    size = models.CharField(max_length=10, choices=Size.choices, default=Size.SMALL)
    weight_kg = models.DecimalField("weight (kg)", max_digits=6, decimal_places=2)
    fragile = models.BooleanField(default=False)
    declared_value = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    insured = models.BooleanField(default=False)
    instructions = models.CharField("delivery instructions", max_length=200, blank=True)

    route = models.CharField(max_length=20, choices=Route.choices)
    charged_weight_kg = models.DecimalField(max_digits=6, decimal_places=2)
    delivery_fee = models.DecimalField(max_digits=10, decimal_places=2)
    pickup_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    insurance_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=10, decimal_places=2)
    payment_method = models.CharField(max_length=15, choices=PaymentMethod.choices)
    payment_status = models.CharField(max_length=10, choices=PaymentStatus.choices, default=PaymentStatus.UNPAID)
    paid_at = models.DateTimeField(null=True, blank=True)
    cash_collected_by = models.ForeignKey(
        Rider, null=True, blank=True, on_delete=models.SET_NULL, related_name="cash_parcels",
        help_text="Rider holding the cash for this parcel until it is handed in.",
    )
    cash_officer = models.ForeignKey(
        StationOfficer, null=True, blank=True, on_delete=models.SET_NULL, related_name="cash_parcels",
        verbose_name="cash collected by officer", help_text="Station officer holding the cash until it is handed in.",
    )
    order_cash = models.DecimalField(
        "cash for the shop order", max_digits=12, decimal_places=2, default=0,
        help_text="Collected from the receiver on delivery for an unpaid cash-on-delivery shop order.",
    )
    cash_collected = models.DecimalField(max_digits=12, decimal_places=2, default=0,
                                         help_text="Cash the rider took for this parcel (fee and/or order).")
    cash_handin = models.ForeignKey("CashHandIn", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="parcels", help_text="When the rider handed this cash in.")
    business = models.ForeignKey("BusinessAccount", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="parcels", help_text="Billed to this account's monthly invoice.")
    invoice = models.ForeignKey("Invoice", null=True, blank=True, on_delete=models.PROTECT, related_name="parcels")

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.BOOKED)
    rider = models.ForeignKey(Rider, null=True, blank=True, on_delete=models.SET_NULL, related_name="parcels")
    received_by = models.CharField(max_length=120, blank=True)
    proof_photo = models.ImageField(upload_to=proof_upload_to, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        permissions = [("dispatch_parcel", "Can use the parcel dispatch desk")]

    def __str__(self):
        return self.tracking_number

    def get_absolute_url(self):
        return reverse("parcels:detail", args=[self.tracking_number])

    def get_tracking_url(self):
        return reverse("parcels:track_number", args=[self.tracking_number])

    def allowed_next(self):
        return self.NEXT.get(self.status, [])

    @property
    def is_paid(self):
        return self.payment_status in (self.PaymentStatus.PAID, self.PaymentStatus.COVERED)

    @property
    def to_station(self):
        return self.delivery_method == self.DeliveryMethod.STATION and self.delivery_hub_id is not None

    @property
    def is_marketplace(self):
        return self.payment_method == self.PaymentMethod.MARKETPLACE

    @property
    def cash_to_collect(self):
        """What the rider must collect, and when ('pickup' / 'delivery'), or None."""
        if self.is_paid:
            return None
        if self.payment_method == self.PaymentMethod.CASH_SENDER:
            return "pickup"
        if self.payment_method == self.PaymentMethod.CASH_RECEIVER:
            return "delivery"
        return None

    @property
    def cash_at_pickup(self):
        return self.total if self.cash_to_collect == "pickup" else 0

    @property
    def cash_at_delivery(self):
        """Everything the rider collects from the receiver: the delivery fee and/or the shop order's cash."""
        if self.status == self.S.DELIVERED:
            return 0
        fee = self.total if self.cash_to_collect == "delivery" else 0
        return fee + self.order_cash

    @property
    def can_cancel(self):
        """Senders may cancel until collection, unless they've paid online (staff handle refunds)."""
        return (self.status in (self.S.AWAITING_PAYMENT, self.S.BOOKED)
                and self.payment_status != self.PaymentStatus.PAID and self.invoice_id is None)

    @property
    def receiver_short_name(self):
        """'Ama Mensah' -> 'Ama M.' for the public tracking page."""
        parts = self.receiver_name.split()
        if len(parts) < 2:
            return parts[0] if parts else ""
        return f"{parts[0]} {parts[-1][0]}."

    @property
    def collect_from(self):
        if self.pickup_method == self.PickupMethod.DROPOFF and self.dropoff_hub:
            return f"Drop-off at {self.dropoff_hub}"
        return f"{self.pickup_address}, {self.pickup_city}"


class ParcelEvent(models.Model):
    """One step in a parcel's journey. Public events show on the tracking page."""

    parcel = models.ForeignKey(Parcel, on_delete=models.CASCADE, related_name="events")
    status = models.CharField(max_length=20, choices=Parcel.Status.choices)
    note = models.CharField(max_length=255, blank=True)
    location = models.CharField(max_length=80, blank=True)
    # Where the rider was when they made the update (optional, from their phone's GPS).
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    is_public = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Rider pay for this step (a pickup or delivery the rider recorded), at the rate in force then.
    rider = models.ForeignKey(Rider, null=True, blank=True, on_delete=models.SET_NULL, related_name="jobs")
    rider_pay = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    rider_payout = models.ForeignKey("RiderPayout", null=True, blank=True, on_delete=models.PROTECT, related_name="jobs")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.parcel}: {self.get_status_display()}"


class CashHandIn(models.Model):
    """Cash a rider or station officer gave to the office: covers a fixed set of parcels."""

    rider = models.ForeignKey(Rider, null=True, blank=True, on_delete=models.PROTECT, related_name="handins")
    officer = models.ForeignKey(StationOfficer, null=True, blank=True, on_delete=models.PROTECT, related_name="handins")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    note = models.CharField(max_length=200, blank=True)
    received_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "cash hand-in"

    def __str__(self):
        return f"{self.rider or self.officer} handed in {self.amount} ({self.created_at:%d %b %Y})"


class RiderPayout(models.Model):
    """Pay sent to a rider for a fixed set of pickups and deliveries."""

    class Method(models.TextChoices):
        MOMO = "momo", "Mobile Money"
        BANK = "bank", "Bank transfer"
        CASH = "cash", "Cash"

    rider = models.ForeignKey(Rider, on_delete=models.PROTECT, related_name="payouts")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method = models.CharField(max_length=8, choices=Method.choices)
    reference = models.CharField(max_length=80, blank=True, help_text="Mobile Money ID or bank reference (not needed for cash).")
    note = models.CharField(max_length=200, blank=True)
    paid_at = models.DateTimeField(default=timezone.now)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")

    class Meta:
        ordering = ["-paid_at", "-pk"]

    def __str__(self):
        return f"{self.rider} paid {self.amount} ({self.paid_at:%d %b %Y})"


class BusinessAccount(models.Model):
    """A business that sends parcels on account and pays one invoice a month."""

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for approval"
        APPROVED = "approved", "Approved"
        SUSPENDED = "suspended", "Suspended"

    name = models.CharField("business name", max_length=120)
    contact_name = models.CharField(max_length=120)
    email = models.EmailField(help_text="Invoices are emailed here.")
    phone = models.CharField(max_length=30)
    address = models.CharField("billing address", max_length=200)
    tax_number = models.CharField("TIN (optional)", max_length=40, blank=True)
    members = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="business_accounts",
                                     help_text="People who can book parcels on this account.")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    credit_limit = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text="Most this account may owe (unbilled parcels plus unpaid invoices). Empty = no limit.",
    )
    payment_days = models.PositiveIntegerField("days to pay", default=14)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def is_approved(self):
        return self.status == self.Status.APPROVED

    def unbilled(self):
        return self.parcels.filter(invoice__isnull=True).exclude(status=Parcel.Status.CANCELLED)

    def owed(self):
        """Unbilled parcels plus unpaid invoices."""
        unbilled = self.unbilled().aggregate(s=models.Sum("total"))["s"] or 0
        unpaid = self.invoices.filter(status=Invoice.Status.UNPAID).aggregate(s=models.Sum("amount"))["s"] or 0
        return unbilled + unpaid


class Invoice(models.Model):
    class Status(models.TextChoices):
        UNPAID = "unpaid", "Unpaid"
        PAID = "paid", "Paid"
        VOID = "void", "Void"

    number = models.CharField(max_length=20, unique=True)
    account = models.ForeignKey(BusinessAccount, on_delete=models.PROTECT, related_name="invoices")
    period_start = models.DateField()
    period_end = models.DateField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.UNPAID)
    issued_at = models.DateTimeField(default=timezone.now)
    due_date = models.DateField()
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_reference = models.CharField(max_length=80, blank=True)

    class Meta:
        ordering = ["-issued_at", "-pk"]
        constraints = [models.UniqueConstraint(fields=["account", "period_start"], name="one_invoice_per_account_month")]

    def __str__(self):
        return self.number

    def get_absolute_url(self):
        return reverse("parcels:invoice", args=[self.number])

    @property
    def is_overdue(self):
        return self.status == self.Status.UNPAID and timezone.localdate() > self.due_date

    def mark_paid(self, reference=""):
        """Invoice settled: every parcel on it is paid."""
        if self.status != self.Status.UNPAID:
            return False
        now = timezone.now()
        self.status, self.paid_at, self.payment_reference = self.Status.PAID, now, reference
        self.save(update_fields=["status", "paid_at", "payment_reference"])
        self.parcels.update(payment_status=Parcel.PaymentStatus.PAID, paid_at=now)
        return True

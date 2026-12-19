from decimal import Decimal

from django import forms
from django.conf import settings

from core.sms import validate_phone
from payments.payswitch import configured as payswitch_configured
from orders.forms import GHANA_REGIONS
from stores.forms import _check_image

from .models import BusinessAccount, Hub, Parcel, Rider

REGION_CHOICES = [(r, r or "Select region") for r in GHANA_REGIONS]


def payment_choices(business=None):
    M = Parcel.PaymentMethod
    choices = [(M.CASH_SENDER, M.CASH_SENDER.label), (M.CASH_RECEIVER, M.CASH_RECEIVER.label)]
    if payswitch_configured():
        choices.insert(0, (M.ONLINE, M.ONLINE.label))
    if business is not None:
        choices.insert(0, (M.INVOICE, f"Bill {business.name} (monthly invoice)"))
    return choices


def _clean_parcel(form, cleaned):
    """Rules shared by the quote and booking forms."""
    method = cleaned.get("pickup_method")
    hub = cleaned.get("dropoff_hub")
    if method == Parcel.PickupMethod.DROPOFF:
        if not hub:
            form.add_error("dropoff_hub", "Choose the hub where you'll drop it off.")
        else:
            cleaned["pickup_city"], cleaned["pickup_region"] = hub.city, hub.region
    else:
        for field in ("pickup_city", "pickup_region"):
            if not cleaned.get(field):
                form.add_error(field, "Required for pickups.")
    if cleaned.get("delivery_method") == Parcel.DeliveryMethod.STATION:
        station = cleaned.get("delivery_hub")
        if not station:
            form.add_error("delivery_hub", "Choose the pickup station where the receiver will collect it.")
        else:
            cleaned["delivery_city"], cleaned["delivery_region"] = station.city, station.region
            if "delivery_address" in form.fields:
                cleaned["delivery_address"] = f"Pickup station: {station.name}, {station.address}"[:200]
    else:
        cleaned["delivery_hub"] = None
        needed = ["delivery_city", "delivery_region"] + (["delivery_address"] if "delivery_address" in form.fields else [])
        for field in needed:
            if not cleaned.get(field) and field not in form.errors:
                form.add_error(field, "Required for delivery to an address.")
    weight = cleaned.get("weight_kg")
    if weight is not None and not (Decimal("0") < weight <= Decimal(settings.PARCEL_MAX_WEIGHT_KG)):
        form.add_error("weight_kg", f"Weight must be more than 0 and at most {settings.PARCEL_MAX_WEIGHT_KG} kg.")
    value = cleaned.get("declared_value") or Decimal(0)
    if value < 0 or value > Decimal(settings.PARCEL_MAX_DECLARED_VALUE):
        form.add_error("declared_value", f"Declared value must be between 0 and {settings.PARCEL_MAX_DECLARED_VALUE}.")
    if cleaned.get("insured") and value <= 0:
        form.add_error("declared_value", "Enter what the contents are worth to insure them.")
    return cleaned


class QuoteForm(forms.Form):
    """Just the details that affect the price (used by the price checker and the live booking summary)."""

    pickup_method = forms.ChoiceField(choices=Parcel.PickupMethod.choices, initial=Parcel.PickupMethod.PICKUP)
    dropoff_hub = forms.ModelChoiceField(Hub.objects.filter(is_active=True), required=False)
    pickup_city = forms.CharField(max_length=80, required=False)
    pickup_region = forms.ChoiceField(choices=REGION_CHOICES, required=False)
    delivery_method = forms.ChoiceField(choices=Parcel.DeliveryMethod.choices, initial=Parcel.DeliveryMethod.DOOR,
                                        required=False)
    delivery_hub = forms.ModelChoiceField(Hub.stations(), required=False)
    delivery_city = forms.CharField(max_length=80, required=False)
    delivery_region = forms.ChoiceField(choices=REGION_CHOICES, required=False)
    size = forms.ChoiceField(choices=Parcel.Size.choices, initial=Parcel.Size.SMALL)
    weight_kg = forms.DecimalField(label="Weight (kg)", max_digits=6, decimal_places=2, initial=1)
    insured = forms.BooleanField(required=False)
    declared_value = forms.DecimalField(max_digits=10, decimal_places=2, required=False)

    def clean(self):
        return _clean_parcel(self, super().clean())


class BookingForm(forms.ModelForm):
    pickup_region = forms.ChoiceField(choices=REGION_CHOICES, required=False)
    delivery_region = forms.ChoiceField(choices=REGION_CHOICES, required=False)
    no_prohibited_items = forms.BooleanField(
        label="This parcel has no cash, weapons, drugs, flammable liquids, gas, live animals or other prohibited items.",
    )

    class Meta:
        model = Parcel
        fields = [
            "sender_name", "sender_phone", "sender_email",
            "pickup_method", "dropoff_hub", "pickup_address", "pickup_city", "pickup_region",
            "receiver_name", "receiver_phone", "receiver_email",
            "delivery_method", "delivery_hub", "delivery_address", "delivery_city", "delivery_region",
            "instructions", "description", "size", "weight_kg", "fragile", "declared_value", "insured",
            "payment_method",
        ]
        labels = {
            "sender_name": "Your name", "sender_phone": "Your phone", "sender_email": "Your email",
            "pickup_address": "Pickup address", "receiver_name": "Receiver's name", "receiver_phone": "Receiver's phone",
            "receiver_email": "Receiver's email (optional)", "delivery_address": "Delivery address",
            "dropoff_hub": "Drop-off hub", "declared_value": "Value of contents", "delivery_method": "Delivery",
            "insured": "Insure it", "fragile": "Fragile: handle with care", "payment_method": "Who pays, and how",
        }
        help_texts = {
            "pickup_address": "House number, street and a landmark, or a GhanaPost GPS address.",
            "delivery_address": "House number, street and a landmark, or a GhanaPost GPS address.",
            "receiver_phone": "We text the receiver the tracking link and call them before delivery.",
            "weight_kg": "An estimate is fine; we check it at collection.",
            "declared_value": f"Needed for insurance ({settings.PARCEL_INSURANCE_PERCENT}% of the value, "
                              f"at least {settings.CURRENCY} {settings.PARCEL_INSURANCE_MIN_FEE}).",
        }
        widgets = {
            "pickup_method": forms.RadioSelect,
            "delivery_method": forms.RadioSelect,
            "payment_method": forms.RadioSelect,
            "size": forms.RadioSelect,
            "description": forms.TextInput(attrs={"placeholder": "e.g. 2 dresses, a phone charger, documents"}),
            "instructions": forms.TextInput(attrs={"placeholder": "e.g. Call on arrival, blue gate (optional)"}),
            "sender_phone": forms.TextInput(attrs={"autocomplete": "tel", "placeholder": "e.g. 024 000 0000"}),
            "receiver_phone": forms.TextInput(attrs={"placeholder": "e.g. 020 000 0000"}),
            "weight_kg": forms.NumberInput(attrs={"step": "0.1", "min": "0.1"}),
            "declared_value": forms.NumberInput(attrs={"step": "1", "min": "0"}),
        }

    def __init__(self, *args, marketplace=False, business=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["dropoff_hub"].queryset = Hub.objects.filter(is_active=True)
        self.fields["dropoff_hub"].empty_label = "Choose a hub"
        self.fields["pickup_city"].required = False
        self.fields["pickup_method"].choices = Parcel.PickupMethod.choices
        # Delivery to a pickup station: only offered once the admin has set up a station.
        self.fields["delivery_hub"].queryset = Hub.stations()
        self.fields["delivery_hub"].empty_label = "Choose a pickup station"
        self.fields["delivery_method"].choices = Parcel.DeliveryMethod.choices
        self.fields["delivery_method"].required = False
        if not Hub.stations().exists():
            del self.fields["delivery_method"], self.fields["delivery_hub"]
        for name in ("delivery_address", "delivery_city"):
            self.fields[name].required = False  # filled from the station when the receiver collects
        self.fields["size"].choices = Parcel.Size.choices
        self.fields["weight_kg"].min_value = None
        self.fields["declared_value"].required = False  # only needed to insure it
        for name in ("sender_phone", "receiver_phone"):
            self.fields[name].validators.append(validate_phone)
        if marketplace:
            del self.fields["payment_method"]  # Wanzam orders already include delivery
        else:
            self.fields["payment_method"].choices = payment_choices(business)
            self.fields["payment_method"].initial = payment_choices(business)[0][0]

    def clean_declared_value(self):
        return self.cleaned_data.get("declared_value") or Decimal("0")

    def clean_delivery_method(self):
        return self.cleaned_data.get("delivery_method") or Parcel.DeliveryMethod.DOOR

    def clean(self):
        cleaned = _clean_parcel(self, super().clean())
        if cleaned.get("pickup_method") == Parcel.PickupMethod.PICKUP and not cleaned.get("pickup_address"):
            self.add_error("pickup_address", "Where should the rider collect it?")
        return cleaned


class TrackForm(forms.Form):
    number = forms.CharField(label="Tracking number", max_length=20,
                             widget=forms.TextInput(attrs={"placeholder": "e.g. WP7K3MZQ2A", "autocomplete": "off"}))

    def clean_number(self):
        return self.cleaned_data["number"].strip().upper().replace(" ", "").replace("-", "")


class AssignForm(forms.Form):
    rider = forms.ModelChoiceField(Rider.objects.filter(is_active=True).select_related("user"), required=False,
                                   empty_label="Not assigned")


class StatusForm(forms.Form):
    status = forms.ChoiceField(choices=Parcel.Status.choices)
    location = forms.CharField(max_length=80, required=False, help_text="Town or hub, shown on the tracking page.")
    note = forms.CharField(max_length=255, required=False, help_text="Shown on the tracking page.")
    received_by = forms.CharField(max_length=120, required=False, label="Received by (name)")
    proof_photo = forms.ImageField(required=False, label="Photo of the delivered parcel (optional)")
    # Filled in by the "Add my location" button (the phone's GPS); both or neither.
    latitude = forms.FloatField(required=False, min_value=-90, max_value=90, widget=forms.HiddenInput)
    longitude = forms.FloatField(required=False, min_value=-180, max_value=180, widget=forms.HiddenInput)

    def clean(self):
        data = super().clean()
        lat, lng = data.get("latitude"), data.get("longitude")
        if lat is None or lng is None:
            data["latitude"] = data["longitude"] = None  # half a position is no position
        else:
            data["latitude"], data["longitude"] = Decimal(f"{lat:.6f}"), Decimal(f"{lng:.6f}")
        return data

    def clean_proof_photo(self):
        return _check_image(self.cleaned_data.get("proof_photo"))


class BusinessApplyForm(forms.ModelForm):
    class Meta:
        model = BusinessAccount
        fields = ["name", "contact_name", "email", "phone", "address", "tax_number"]
        help_texts = {"address": "Shown on your invoices."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["phone"].validators.append(validate_phone)

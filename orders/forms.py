from django import forms

from core.sms import validate_phone
from payments.payswitch import configured as payswitch_configured

from .models import GHANA_REGIONS, Order  # noqa: F401 (GHANA_REGIONS is imported from here by parcels)


def payment_choices():
    choices = [(Order.PaymentMethod.COD, Order.PaymentMethod.COD.label)]
    if payswitch_configured():
        choices.append((Order.PaymentMethod.ONLINE, Order.PaymentMethod.ONLINE.label))
    return choices


HOME, STATION = "home", "station"


class CheckoutForm(forms.ModelForm):
    region = forms.ChoiceField(choices=[(r, r or "Select region") for r in GHANA_REGIONS], required=False,
                               help_text="Delivery fees depend on the region and your order's weight.")
    # Only shown once the admin has set up a pickup station.
    delivery_method = forms.ChoiceField(
        choices=[(HOME, "Home delivery"), (STATION, "Pick up at a station")], widget=forms.RadioSelect,
        initial=HOME, required=False,
    )
    payment_method = forms.ChoiceField(widget=forms.RadioSelect)

    class Meta:
        model = Order
        fields = ["full_name", "email", "phone", "address", "city", "region", "pickup_station", "notes"]
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 3, "placeholder": "Landmark, delivery instructions (optional)"}),
            "phone": forms.TextInput(attrs={"placeholder": "e.g. 024 000 0000", "autocomplete": "tel"}),
            "address": forms.TextInput(attrs={"autocomplete": "street-address"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["payment_method"].choices = payment_choices()
        self.fields["payment_method"].initial = Order.PaymentMethod.COD
        self.fields["phone"].validators.append(validate_phone)
        self.fields["phone"].help_text = "We'll text you order updates on this number."
        from parcels.models import Hub  # parcels imports orders, so import late

        stations = Hub.stations()
        if stations.exists():
            self.fields["pickup_station"].queryset = stations
            self.fields["pickup_station"].empty_label = "Choose a pickup station"
            self.fields["pickup_station"].label = "Pickup station"
            self.fields["pickup_station"].help_text = "Collect your order here with your ID. We'll text you when it's ready."
        else:
            del self.fields["delivery_method"], self.fields["pickup_station"]
        self.fields["address"].required = self.fields["city"].required = False  # not needed for a station

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("delivery_method") == STATION:
            station = cleaned.get("pickup_station")
            if not station:
                self.add_error("pickup_station", "Choose where you'll collect your order.")
            else:
                cleaned["address"] = f"Pickup station: {station.name}, {station.address}"[:200]
                cleaned["city"], cleaned["region"] = station.city, station.region
        else:
            cleaned["pickup_station"] = None
            for field, message in (("address", "Where should we deliver?"), ("city", "Which town or city?"),
                                   ("region", "Choose your region.")):
                if not cleaned.get(field) and field not in self.errors:
                    self.add_error(field, message)
        return cleaned

    @property
    def station(self):
        """The pickup station picked so far (for the price shown), or None."""
        if "pickup_station" not in self.fields or self["delivery_method"].value() != STATION:
            return None
        try:
            return self.fields["pickup_station"].clean(self["pickup_station"].value())
        except forms.ValidationError:
            return None

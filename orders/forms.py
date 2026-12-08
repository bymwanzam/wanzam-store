from django import forms

from core.sms import validate_phone
from payments.payswitch import configured as payswitch_configured

from .models import GHANA_REGIONS, Order  # noqa: F401 (GHANA_REGIONS is imported from here by parcels)


def payment_choices():
    choices = [(Order.PaymentMethod.COD, Order.PaymentMethod.COD.label)]
    if payswitch_configured():
        choices.append((Order.PaymentMethod.ONLINE, Order.PaymentMethod.ONLINE.label))
    return choices


class CheckoutForm(forms.ModelForm):
    region = forms.ChoiceField(choices=[(r, r or "Select region") for r in GHANA_REGIONS],
                               help_text="Delivery fees depend on the region.")
    payment_method = forms.ChoiceField(widget=forms.RadioSelect)

    class Meta:
        model = Order
        fields = ["full_name", "email", "phone", "address", "city", "region", "notes"]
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

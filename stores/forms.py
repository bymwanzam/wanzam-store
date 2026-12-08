from django import forms

from catalog.models import Category, Product
from core.sms import validate_phone

from .models import Store

IMAGE_MAX_BYTES = 4 * 1024 * 1024


def _check_image(image):
    if image and getattr(image, "size", 0) > IMAGE_MAX_BYTES:
        raise forms.ValidationError("Images must be 4 MB or smaller.")
    return image


class StoreForm(forms.ModelForm):
    class Meta:
        model = Store
        fields = ["name", "tagline", "description", "logo", "phone", "email", "city"]
        widgets = {"description": forms.Textarea(attrs={"rows": 4})}
        help_texts = {
            "name": "Shown to customers. Must be unique.",
            "phone": "New orders are texted to this number (or your account's phone if empty).",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["phone"].validators.append(validate_phone)

    def clean_logo(self):
        return _check_image(self.cleaned_data.get("logo"))


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            "name", "category", "short_description", "description",
            "price", "compare_at_price", "stock", "image", "is_active",
        ]
        widgets = {"description": forms.Textarea(attrs={"rows": 6})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.select_related("parent")

    def clean_image(self):
        return _check_image(self.cleaned_data.get("image"))

    def clean(self):
        data = super().clean()
        price, before = data.get("price"), data.get("compare_at_price")
        if before is not None and price is not None and before <= price:
            self.add_error("compare_at_price", "Must be higher than the price, or left empty.")
        return data

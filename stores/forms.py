from django import forms

from catalog.models import Brand, Category, Product, ProductImage, ProductVariant
from catalog.forms import OptionTypeWidget
from core.sms import validate_phone

from .models import Store

IMAGE_MAX_BYTES = 4 * 1024 * 1024
MAX_GALLERY = 8  # extra photos per product, besides the main one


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


class PayoutDetailsForm(forms.ModelForm):
    """Where the vendor wants to receive their earnings."""

    class Meta:
        model = Store
        fields = ["payout_method", "momo_network", "bank_name", "account_name", "account_number"]
        widgets = {"payout_method": forms.RadioSelect}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["payout_method"].required = True
        self.fields["payout_method"].choices = Store.PayoutMethod.choices
        self.fields["account_name"].required = True
        self.fields["account_number"].required = True

    def clean(self):
        data = super().clean()
        method = data.get("payout_method")
        if method == Store.PayoutMethod.MOMO:
            if not data.get("momo_network"):
                self.add_error("momo_network", "Choose your Mobile Money network.")
            number = data.get("account_number")
            if number:
                try:
                    validate_phone(number)
                except forms.ValidationError as exc:
                    self.add_error("account_number", exc)
            data["bank_name"] = ""
        elif method == Store.PayoutMethod.BANK:
            if not data.get("bank_name"):
                self.add_error("bank_name", "Enter the bank and branch.")
            data["momo_network"] = ""
        return data


class MultipleImageInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.ImageField):
    """Several photos from one file input (each checked like a normal image upload)."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleImageInput(attrs={"accept": "image/*"}))
        kwargs.setdefault("required", False)
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        files = data if isinstance(data, (list, tuple)) else [data] if data else []
        return [_check_image(super(MultipleImageField, self).clean(f, initial)) for f in files]


class ProductForm(forms.ModelForm):
    # Typed, not picked: an existing brand is suggested as the seller types, and a new name creates the brand.
    brand_name = forms.CharField(
        label="Brand", max_length=60, required=False,
        help_text='Who makes it, e.g. "Samsung" or "Nike". Leave empty for unbranded or home-made items.',
        widget=forms.TextInput(attrs={"list": "brand-list", "autocomplete": "off"}),
    )
    new_photos = MultipleImageField(
        label="Add more photos", help_text=f"Up to {MAX_GALLERY} extra photos, 4 MB each. Hold Ctrl (or Shift) to pick several.",
    )

    class Meta:
        model = Product
        fields = [
            "sales_channel", "name", "category", "short_description", "description",
            "price", "compare_at_price", "stock", "barcode", "weight_kg", "warranty", "variant_label", "image", "is_active",
        ]
        widgets = {"description": forms.Textarea(attrs={"rows": 6}), "sales_channel": forms.RadioSelect}
        labels = {"image": "Main photo", "variant_label": "Options customers choose"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.select_related("parent")
        self.fields["variant_label"].widget = OptionTypeWidget()
        self.fields["variant_label"].help_text = 'What customers pick, e.g. Size. Choose "Other" to type your own.'
        if self.instance.brand_id:
            self.fields["brand_name"].initial = self.instance.brand.name
        self.fields["weight_kg"].required = False  # empty keeps the usual 0.5 kg
        self.fields["barcode"].widget.attrs.update({"autocomplete": "off"})
        # A page opened before this choice existed doesn't send it: keep what the product had (both, when new).
        self.fields["sales_channel"].required = False

    def clean_sales_channel(self):
        return self.cleaned_data.get("sales_channel") or self.instance.sales_channel or Product.Channel.BOTH

    def clean_barcode(self):
        code = clean_barcode(self.cleaned_data.get("barcode"))
        if code and barcode_owner(self.instance.store, code, product=self.instance):
            raise forms.ValidationError(f"Another of your products already uses barcode {code}.")
        return code

    def clean_weight_kg(self):
        weight = self.cleaned_data.get("weight_kg")
        return weight if weight is not None else Product._meta.get_field("weight_kg").default

    def save(self, commit=True):
        self.instance.brand = Brand.for_name(self.cleaned_data.get("brand_name"))
        return super().save(commit)

    def clean_image(self):
        return _check_image(self.cleaned_data.get("image"))

    def clean_new_photos(self):
        photos = self.cleaned_data.get("new_photos") or []
        existing = self.instance.gallery.count() if self.instance.pk else 0
        removing = len(self.data.getlist("remove_photo")) if hasattr(self.data, "getlist") else 0
        if existing - removing + len(photos) > MAX_GALLERY:
            raise forms.ValidationError(f"A product can have up to {MAX_GALLERY} extra photos.")
        return photos

    def clean(self):
        data = super().clean()
        price, before = data.get("price"), data.get("compare_at_price")
        if before is not None and price is not None and before <= price:
            self.add_error("compare_at_price", "Must be higher than the price, or left empty.")
        return data


def clean_barcode(value):
    """Scanners and people add spaces; a barcode is compared without them."""
    return "".join((value or "").split())


def barcode_owner(store, code, *, product=None, variant=None):
    """The product or option in this store (other than the ones given) that already has this barcode, if any."""
    if not code or store is None:
        return None
    products = Product.objects.filter(store=store, barcode=code)
    variants = ProductVariant.objects.filter(product__store=store, barcode=code)
    if product is not None and product.pk:
        products = products.exclude(pk=product.pk)
        if variant is None:
            variants = variants.exclude(product=product)  # the product may share a code with its own option
    if variant is not None and variant.pk:
        variants = variants.exclude(pk=variant.pk)
    return products.first() or variants.first()


class VariantForm(forms.ModelForm):
    class Meta:
        model = ProductVariant
        fields = ["name", "price", "stock", "barcode", "is_active"]
        widgets = {
            "barcode": forms.TextInput(attrs={"placeholder": "Optional", "autocomplete": "off"}),
            "name": forms.TextInput(attrs={"placeholder": "e.g. Medium"}),
            "price": forms.NumberInput(attrs={"placeholder": "Same as product", "step": "0.01"}),
        }

    def clean_barcode(self):
        return clean_barcode(self.cleaned_data.get("barcode"))


class BaseVariantFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        names, codes = [], []
        for form in self.forms:
            if not form.cleaned_data or form.cleaned_data.get("DELETE") or not form.cleaned_data.get("name"):
                continue
            name = form.cleaned_data["name"].strip().lower()
            if name in names:
                raise forms.ValidationError("Two options have the same name.")
            names.append(name)
            code = form.cleaned_data.get("barcode")
            if not code:
                continue
            if code in codes:
                raise forms.ValidationError(f"Two options have the same barcode ({code}).")
            if barcode_owner(self.instance.store, code, product=self.instance, variant=form.instance):
                form.add_error("barcode", f"Another of your products already uses barcode {code}.")
            codes.append(code)


VariantFormSet = forms.inlineformset_factory(
    Product, ProductVariant, form=VariantForm, formset=BaseVariantFormSet,
    extra=3, can_delete=True, max_num=50, validate_max=True,
)

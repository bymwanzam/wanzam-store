import json

from django import forms

from .models import Review

OTHER = "__other__"
# What customers choose on a product with options. "Other" lets the seller type anything else.
OPTION_TYPES = [
    "Size", "Colour", "Size / Colour", "Shoe size", "Storage", "Colour / Storage", "Weight", "Volume",
    "Flavour", "Scent", "Style", "Pack size", "Length",
]

# Ready-made values, in the order customers expect to see them. Types not listed here are typed freely.
OPTION_PRESETS = {
    "Size": ["XS", "S", "M", "L", "XL", "XXL", "XXXL"],
    "Shoe size": [str(n) for n in range(36, 47)],
    "Colour": ["Black", "White", "Grey", "Red", "Blue", "Navy", "Green", "Yellow", "Orange", "Pink", "Purple",
               "Brown", "Beige", "Gold", "Silver"],
    "Storage": ["16GB", "32GB", "64GB", "128GB", "256GB", "512GB", "1TB"],
    "Weight": ["250g", "500g", "1kg", "2kg", "5kg", "10kg", "25kg", "50kg"],
    "Volume": ["250ml", "330ml", "500ml", "750ml", "1L", "1.5L", "2L", "5L"],
    "Pack size": ["Single", "Pack of 2", "Pack of 3", "Pack of 6", "Pack of 12", "Pack of 24"],
}


def presets_for(label):
    """The preset lists for each part of an options label ("Size / Colour" has two parts), or None if any part has none."""
    parts = [p.strip() for p in (label or "").split("/") if p.strip()]
    lists = []
    for part in parts:
        match = next((v for k, v in OPTION_PRESETS.items() if k.lower() == part.lower()), None)
        if match is None:
            return None
        lists.append(match)
    return lists or None


def order_variants(product):
    """Number a product's options in the standard order (S, M, L... or M / Black, M / White, L / Black...).
    Options that aren't from the lists keep the order they were added in, after the others."""
    lists = presets_for(product.variant_label) or []
    lowered = [[v.lower() for v in values] for values in lists]

    def key(variant):
        parts = [p.strip().lower() for p in variant.name.split("/")]
        if lowered and len(parts) == len(lowered) and all(p in values for p, values in zip(parts, lowered)):
            return (0, [values.index(p) for p, values in zip(parts, lowered)], variant.pk)
        return (1, [], variant.pk)

    for i, variant in enumerate(sorted(product.variants.all(), key=key)):
        if variant.sort_order != i:
            variant.sort_order = i
            variant.save(update_fields=["sort_order"])


class OptionTypeWidget(forms.MultiWidget):
    """A drop-down of common option types, with a text box for "Other…". Saves one plain text value."""

    def __init__(self, attrs=None):
        choices = [("", "No options (one version only)")] + [(o, o) for o in OPTION_TYPES] + [(OTHER, "Other… (type it)")]
        super().__init__([
            forms.Select(choices=choices, attrs={"class": "vl-select", "data-presets": json.dumps(OPTION_PRESETS)}),
            forms.TextInput(attrs={"class": "vl-other", "placeholder": "Type it, e.g. Ring size", "maxlength": 40}),
        ], attrs)

    def decompress(self, value):
        if not value:
            return ["", ""]
        match = next((o for o in OPTION_TYPES if o.lower() == value.strip().lower()), None)
        return [match, ""] if match else [OTHER, value]

    def value_from_datadict(self, data, files, name):
        picked, typed = super().value_from_datadict(data, files, name)
        if picked == OTHER:
            return (typed or "").strip()
        return picked or ""

    def value_omitted_from_data(self, data, files, name):
        return all(w.value_omitted_from_data(data, files, name + w_name)
                   for w_name, w in zip(self.widgets_names, self.widgets))


class ReviewForm(forms.ModelForm):
    rating = forms.TypedChoiceField(
        choices=[(i, f"{i} star{'s' if i > 1 else ''}") for i in range(5, 0, -1)],
        coerce=int, widget=forms.RadioSelect,
    )

    class Meta:
        model = Review
        fields = ["rating", "title", "comment"]
        widgets = {"title": forms.TextInput(attrs={"placeholder": "Sum it up, e.g. \"Works well\" (optional)"}),
                   "comment": forms.Textarea(attrs={"rows": 3, "placeholder": "What did you like or dislike?"})}

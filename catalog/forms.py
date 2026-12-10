from django import forms

from .models import Review

OTHER = "__other__"
# What customers choose on a product with options. "Other" lets the seller type anything else.
OPTION_TYPES = [
    "Size", "Colour", "Size / Colour", "Shoe size", "Storage", "Colour / Storage", "Weight", "Volume",
    "Flavour", "Scent", "Style", "Pack size", "Length",
]


class OptionTypeWidget(forms.MultiWidget):
    """A drop-down of common option types, with a text box for "Other…". Saves one plain text value."""

    def __init__(self, attrs=None):
        choices = [("", "No options (one version only)")] + [(o, o) for o in OPTION_TYPES] + [(OTHER, "Other… (type it)")]
        super().__init__([
            forms.Select(choices=choices, attrs={"class": "vl-select"}),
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
        fields = ["rating", "comment"]
        widgets = {"comment": forms.Textarea(attrs={"rows": 3, "placeholder": "What did you like or dislike?"})}

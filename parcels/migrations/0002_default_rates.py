from decimal import Decimal

from django.db import migrations

# Starting prices in GHS. Change them any time under Admin > Parcel services > Rates.
DEFAULT_RATES = [
    ("same_city", Decimal("25.00"), Decimal("2"), Decimal("4.00"), "Same day or next day"),
    ("same_region", Decimal("35.00"), Decimal("2"), Decimal("6.00"), "1-2 working days"),
    ("other_region", Decimal("55.00"), Decimal("2"), Decimal("9.00"), "2-4 working days"),
]


def add_rates(apps, schema_editor):
    Rate = apps.get_model("parcels", "Rate")
    for route, base, included, extra, eta in DEFAULT_RATES:
        Rate.objects.get_or_create(
            route=route, defaults={"base_fee": base, "included_kg": included, "per_extra_kg": extra, "eta": eta}
        )


class Migration(migrations.Migration):
    dependencies = [("parcels", "0001_initial")]
    operations = [migrations.RunPython(add_rates, migrations.RunPython.noop)]

"""The public courier service, with its business accounts, was retired: stop making monthly invoices.

Existing invoices and business accounts stay, so staff can still see them and mark old invoices paid.
"""
from django.db import migrations


def remove_schedule(apps, schema_editor):
    apps.get_model("django_q", "Schedule").objects.filter(name="Monthly parcel invoices").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("parcels", "0008_pickup_stations"),
        ("django_q", "0019_alter_task_options_alter_ormq_key_alter_ormq_lock_and_more"),
    ]
    operations = [migrations.RunPython(remove_schedule, migrations.RunPython.noop)]

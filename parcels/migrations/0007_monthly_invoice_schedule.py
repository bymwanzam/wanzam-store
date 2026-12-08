"""Create last month's business invoices on the 1st of each month, at 06:00, on the background worker."""
from datetime import datetime, time

from django.db import migrations
from django.utils import timezone

NAME = "Monthly parcel invoices"


def add_schedule(apps, schema_editor):
    Schedule = apps.get_model("django_q", "Schedule")
    today = timezone.localdate()
    first_next = today.replace(year=today.year + (today.month == 12), month=today.month % 12 + 1, day=1)
    Schedule.objects.get_or_create(name=NAME, defaults={
        "func": "django.core.management.call_command", "args": "'make_invoices'",
        "schedule_type": "M", "repeats": -1,
        "next_run": timezone.make_aware(datetime.combine(first_next, time(6, 0))),
    })


def remove_schedule(apps, schema_editor):
    apps.get_model("django_q", "Schedule").objects.filter(name=NAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("parcels", "0006_alter_parcel_payment_method_businessaccount_and_more"),
        ("django_q", "0019_alter_task_options_alter_ormq_key_alter_ormq_lock_and_more"),
    ]
    operations = [migrations.RunPython(add_schedule, remove_schedule)]

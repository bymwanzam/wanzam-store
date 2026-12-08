"""Run `check_payments` every 10 minutes on the background worker (python manage.py qcluster).

It only runs while the worker is running; the Windows scheduled task in the README does the
same job without the worker. Running both is harmless (each payment is confirmed once).
"""
from django.db import migrations

NAME = "Check waiting payments"


def add_schedule(apps, schema_editor):
    Schedule = apps.get_model("django_q", "Schedule")
    Schedule.objects.get_or_create(name=NAME, defaults={
        "func": "django.core.management.call_command", "args": "'check_payments'",
        "schedule_type": "I", "minutes": 10, "repeats": -1,
    })


def remove_schedule(apps, schema_editor):
    apps.get_model("django_q", "Schedule").objects.filter(name=NAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("payments", "0003_payswitch"),
        ("django_q", "0019_alter_task_options_alter_ormq_key_alter_ormq_lock_and_more"),
    ]
    operations = [migrations.RunPython(add_schedule, remove_schedule)]

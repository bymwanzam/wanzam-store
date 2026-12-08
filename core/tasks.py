"""Running slow work (emails, texts) after the request, optionally in a background worker.

    run_later("orders.notifications._send_confirmation", order.pk, False)

The function runs once the current database transaction commits (so it sees the saved data).
With BACKGROUND_TASKS=true it goes to the django-q2 queue and the worker (`python manage.py qcluster`)
runs it, so the customer isn't kept waiting for the email or SMS provider; otherwise it runs straight
away in the request. If the queue can't be reached, it runs straight away rather than being lost.
Arguments must be simple values (ids, strings, booleans), because queued tasks are stored.
"""
import logging

from django.conf import settings
from django.db import transaction
from django.utils.module_loading import import_string

log = logging.getLogger(__name__)


def _run_now(path, args):
    try:
        import_string(path)(*args)
    except Exception:  # noqa: BLE001 - a notification must never break the request that triggered it
        log.exception("Task %s%r failed", path, args)


def _dispatch(path, args):
    if settings.BACKGROUND_TASKS:
        try:
            from django_q.tasks import async_task

            async_task(path, *args, task_name=path.rsplit(".", 1)[-1][:100])
            return
        except Exception:  # noqa: BLE001
            log.exception("Could not queue %s; running it now instead", path)
    _run_now(path, args)


def run_later(path, *args):
    transaction.on_commit(lambda: _dispatch(path, args))

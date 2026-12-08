from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from payments import payswitch, services
from payments.models import Payment


class Command(BaseCommand):
    help = (
        "Ask PaySwitch about online payments that are still waiting, e.g. customers who approved the "
        "Mobile Money prompt but closed the page. Run every 10-15 minutes (Task Scheduler or cron)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--hours", type=int, default=48, help="How far back to look (default 48).")
        parser.add_argument("--min-age", type=int, default=5,
                            help="Skip attempts younger than this many minutes; the customer may still be paying.")

    def handle(self, *, hours, min_age, **options):
        if not payswitch.configured():
            self.stdout.write("PaySwitch is not set up; nothing to check.")
            return
        now = timezone.now()
        waiting = Payment.objects.filter(
            provider=services.PROVIDER, status=Payment.Status.INITIALIZED,
            created_at__gte=now - timedelta(hours=hours), created_at__lte=now - timedelta(minutes=min_age),
        )
        counts = {"paid": 0, "failed": 0, "waiting": 0, "errors": 0}
        for payment in waiting:
            try:
                payment = services.check(payment)
            except payswitch.PaySwitchError as exc:
                counts["errors"] += 1
                self.stderr.write(f"{payment.reference}: {exc}")
                continue
            key = {Payment.Status.SUCCESS: "paid", Payment.Status.FAILED: "failed"}.get(payment.status, "waiting")
            counts[key] += 1
            if key != "waiting":
                self.stdout.write(f"{payment.reference} ({payment.target}): {key}")
        # Attempts nobody finished within the window are closed so they stop being checked.
        abandoned = Payment.objects.filter(
            provider=services.PROVIDER, status=Payment.Status.INITIALIZED, created_at__lt=now - timedelta(hours=hours)
        ).update(status=Payment.Status.ABANDONED)
        self.stdout.write(self.style.SUCCESS(
            f"Checked {sum(counts.values())}: {counts['paid']} paid, {counts['failed']} failed, "
            f"{counts['waiting']} still waiting, {counts['errors']} errors. Closed {abandoned} old attempts."
        ))

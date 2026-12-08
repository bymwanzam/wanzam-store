from django.core.management.base import BaseCommand, CommandError

from parcels.invoicing import make_invoices, month_bounds, previous_month


class Command(BaseCommand):
    help = "Create last month's invoices for business accounts (runs by itself on the 1st with the worker)."

    def add_arguments(self, parser):
        parser.add_argument("--month", help="Bill a different month, e.g. 2026-11.")

    def handle(self, *args, month=None, **options):
        if month:
            try:
                year, mon = (int(x) for x in month.split("-"))
                start, end = month_bounds(year, mon)
            except (ValueError, TypeError):
                raise CommandError("Use --month YYYY-MM, e.g. --month 2026-11.")
        else:
            start, end = previous_month()
        made = make_invoices(start, end)
        for inv in made:
            self.stdout.write(f"{inv.number}  {inv.account}  {inv.amount}")
        self.stdout.write(self.style.SUCCESS(f"{len(made)} invoice(s) for {start:%B %Y}."))

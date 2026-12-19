"""Riders' cash and pay, and station officers' cash: what each holds for the office, what riders have earned,
and recording both.

Cash: a parcel's `cash_collected` stays with the rider who took it until a CashHandIn covers it.
Pay: each pickup/delivery a rider records earns `rider_pay` (their rate at the time) until a
RiderPayout covers it. Both work like vendor payouts: a record covers exactly the rows shown to
staff, so nothing is counted twice.
"""
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone

from .models import CashHandIn, Parcel, ParcelEvent, RiderPayout

ZERO = Decimal("0.00")


class SettlementError(Exception):
    pass


def cash_held(rider):
    return Parcel.objects.filter(cash_collected_by=rider, cash_collected__gt=0, cash_handin__isnull=True)


def officer_cash_held(officer):
    return Parcel.objects.filter(cash_officer=officer, cash_collected__gt=0, cash_handin__isnull=True)


def officer_summary(officer):
    cash = officer_cash_held(officer).aggregate(total=Sum("cash_collected"), n=Count("pk"))
    return {"cash": cash["total"] or ZERO, "cash_parcels": cash["n"]}


def unpaid_jobs(rider):
    return ParcelEvent.objects.filter(rider=rider, rider_pay__gt=0, rider_payout__isnull=True)


def summary(rider):
    cash = cash_held(rider).aggregate(total=Sum("cash_collected"), n=Count("pk"))
    jobs = unpaid_jobs(rider).aggregate(total=Sum("rider_pay"), n=Count("pk"))
    return {"cash": cash["total"] or ZERO, "cash_parcels": cash["n"], "pay": jobs["total"] or ZERO, "jobs": jobs["n"]}


def _check_expected(actual, expected, what):
    if expected is not None and actual != Decimal(expected):
        raise SettlementError(f"The {what} changed to {actual} while you were on this page. Check it and try again.")


@transaction.atomic
def record_handin(rider, *, by, expected_amount=None, note=""):
    parcels = list(cash_held(rider).select_for_update())
    amount = sum((p.cash_collected for p in parcels), ZERO)
    if not parcels:
        raise SettlementError(f"{rider} isn't holding any cash.")
    _check_expected(amount, expected_amount, "cash held")
    handin = CashHandIn.objects.create(rider=rider, amount=amount, received_by=by, note=note.strip())
    Parcel.objects.filter(pk__in=[p.pk for p in parcels]).update(cash_handin=handin)
    return handin


@transaction.atomic
def record_officer_handin(officer, *, by, expected_amount=None, note=""):
    parcels = list(officer_cash_held(officer).select_for_update())
    amount = sum((p.cash_collected for p in parcels), ZERO)
    if not parcels:
        raise SettlementError(f"{officer} isn't holding any cash.")
    _check_expected(amount, expected_amount, "cash held")
    handin = CashHandIn.objects.create(officer=officer, amount=amount, received_by=by, note=note.strip())
    Parcel.objects.filter(pk__in=[p.pk for p in parcels]).update(cash_handin=handin)
    return handin


@transaction.atomic
def record_payout(rider, *, by, method, reference="", expected_amount=None, note=""):
    jobs = list(unpaid_jobs(rider).select_for_update())
    amount = sum((j.rider_pay for j in jobs), ZERO)
    if not jobs:
        raise SettlementError(f"{rider} has no unpaid jobs.")
    _check_expected(amount, expected_amount, "pay owed")
    if method != RiderPayout.Method.CASH and not reference.strip():
        raise SettlementError("Enter the Mobile Money or bank reference.")
    payout = RiderPayout.objects.create(rider=rider, amount=amount, method=method, reference=reference.strip(),
                                        note=note.strip(), recorded_by=by, paid_at=timezone.now())
    ParcelEvent.objects.filter(pk__in=[j.pk for j in jobs]).update(rider_payout=payout)
    return payout

from decimal import Decimal, InvalidOperation

from django.contrib import admin, messages
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html

from . import services, settlements
from .models import (BusinessAccount, CashHandIn, Hub, Invoice, Parcel, ParcelEvent, Rate, Rider, RiderPayout,
                     StationOfficer)


@admin.register(Rate)
class RateAdmin(admin.ModelAdmin):
    list_display = ["route", "base_fee", "included_kg", "per_extra_kg", "eta"]
    list_editable = ["base_fee", "included_kg", "per_extra_kg", "eta"]


@admin.register(Hub)
class HubAdmin(admin.ModelAdmin):
    list_display = ["name", "city", "region", "phone", "opening_hours", "is_pickup_station", "pickup_discount", "is_active"]
    list_filter = ["region", "is_active", "is_pickup_station"]
    list_editable = ["is_pickup_station", "pickup_discount", "is_active"]
    search_fields = ["name", "city"]


def _decimal(value):
    try:
        return Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        return None


@admin.register(Rider)
class RiderAdmin(admin.ModelAdmin):
    list_display = ["user", "city", "vehicle", "pay_per_pickup", "pay_per_delivery", "is_active"]
    list_filter = ["city", "is_active"]
    autocomplete_fields = ["user"]
    change_list_template = "admin/parcels/rider/change_list.html"

    def get_urls(self):
        view = self.admin_site.admin_view
        return [
            path("money/", view(self.money_view), name="parcels_rider_money"),
            path("<int:rider_id>/settle/", view(self.settle_view), name="parcels_rider_settle"),
        ] + super().get_urls()

    def money_view(self, request):
        rows = []
        for rider in Rider.objects.select_related("user"):
            s = settlements.summary(rider)
            if s["cash"] or s["pay"]:
                rows.append({"rider": rider, **s})
        return TemplateResponse(request, "admin/parcels/rider/money.html", {
            **self.admin_site.each_context(request), "opts": self.model._meta, "title": "Riders' cash and pay",
            "rows": rows,
            "total_cash": sum((r["cash"] for r in rows), Decimal(0)),
            "total_pay": sum((r["pay"] for r in rows), Decimal(0)),
        })

    def settle_view(self, request, rider_id):
        rider = get_object_or_404(Rider.objects.select_related("user"), pk=rider_id)
        if request.method == "POST":
            what = request.POST.get("what")
            try:
                if what == "cash" and request.user.has_perm("parcels.add_cashhandin"):
                    handin = settlements.record_handin(
                        rider, by=request.user, expected_amount=_decimal(request.POST.get("expected_amount")),
                        note=request.POST.get("note", ""))
                    messages.success(request, f"Recorded {handin.amount} in cash from {rider}.")
                elif what == "pay" and request.user.has_perm("parcels.add_riderpayout"):
                    payout = settlements.record_payout(
                        rider, by=request.user, method=request.POST.get("method", ""),
                        reference=request.POST.get("reference", ""), note=request.POST.get("note", ""),
                        expected_amount=_decimal(request.POST.get("expected_amount")))
                    messages.success(request, f"Recorded {payout.amount} paid to {rider}.")
                else:
                    messages.error(request, "You don't have permission to do that.")
            except settlements.SettlementError as exc:
                messages.error(request, str(exc))
            return redirect("admin:parcels_rider_settle", rider_id=rider.pk)
        return TemplateResponse(request, "admin/parcels/rider/settle.html", {
            **self.admin_site.each_context(request), "opts": self.model._meta, "title": f"Settle up with {rider}",
            "rider": rider, "summary": settlements.summary(rider),
            "cash_parcels": settlements.cash_held(rider).order_by("delivered_at", "pk"),
            "jobs": settlements.unpaid_jobs(rider).select_related("parcel").order_by("created_at"),
            "methods": RiderPayout.Method.choices,
            "handins": rider.handins.all()[:10], "payouts": rider.payouts.all()[:10],
        })


@admin.register(StationOfficer)
class StationOfficerAdmin(admin.ModelAdmin):
    """Officers run pickup stations. Their page is /parcels/station/ (linked in the site header once signed in)."""

    list_display = ["user", "hub", "cash_held", "settle_link", "is_active"]
    list_filter = ["hub", "is_active"]
    autocomplete_fields = ["user", "hub"]

    @admin.display(description="cash held")
    def cash_held(self, obj):
        cash = settlements.officer_summary(obj)["cash"]
        return f"{cash:,.2f}" if cash else "-"

    @admin.display(description="cash hand-in")
    def settle_link(self, obj):
        url = reverse("admin:parcels_stationofficer_settle", args=[obj.pk])
        return format_html('<a href="{}">Record cash</a>', url)

    def get_urls(self):
        view = self.admin_site.admin_view
        return [path("<int:officer_id>/settle/", view(self.settle_view), name="parcels_stationofficer_settle")] \
            + super().get_urls()

    def settle_view(self, request, officer_id):
        officer = get_object_or_404(StationOfficer.objects.select_related("user", "hub"), pk=officer_id)
        if request.method == "POST":
            if not request.user.has_perm("parcels.add_cashhandin"):
                messages.error(request, "You don't have permission to do that.")
            else:
                try:
                    handin = settlements.record_officer_handin(
                        officer, by=request.user, expected_amount=_decimal(request.POST.get("expected_amount")),
                        note=request.POST.get("note", ""))
                    messages.success(request, f"Recorded {handin.amount} in cash from {officer}.")
                except settlements.SettlementError as exc:
                    messages.error(request, str(exc))
            return redirect("admin:parcels_stationofficer_settle", officer_id=officer.pk)
        return TemplateResponse(request, "admin/parcels/stationofficer/settle.html", {
            **self.admin_site.each_context(request), "opts": self.model._meta, "title": f"Cash from {officer}",
            "officer": officer, "summary": settlements.officer_summary(officer),
            "cash_parcels": settlements.officer_cash_held(officer).select_related("order").order_by("delivered_at", "pk"),
            "handins": officer.handins.all()[:10],
        })


@admin.register(CashHandIn)
class CashHandInAdmin(admin.ModelAdmin):
    list_display = ["__str__", "amount", "created_at", "received_by"]
    list_filter = ["created_at", "rider", "officer"]
    readonly_fields = ["rider", "officer", "amount", "received_by", "created_at"]
    fields = readonly_fields + ["note"]

    def has_add_permission(self, request):
        return False  # recorded from Riders > Cash and pay (or a station officer's page), which works out the amount

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(RiderPayout)
class RiderPayoutAdmin(admin.ModelAdmin):
    list_display = ["rider", "amount", "method", "reference", "paid_at", "recorded_by"]
    list_filter = ["method", "paid_at", "rider"]
    readonly_fields = ["rider", "amount", "method", "reference", "paid_at", "recorded_by"]
    fields = readonly_fields + ["note"]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class EventInline(admin.TabularInline):
    model = ParcelEvent
    extra = 0
    can_delete = False
    fields = ["created_at", "status", "location", "note", "is_public", "created_by"]
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Parcel)
class ParcelAdmin(admin.ModelAdmin):
    list_display = ["tracking_number", "sender_name", "pickup_city", "delivery_city", "receiver_name",
                    "total", "payment_method", "payment_status", "status", "rider", "created_at"]
    list_filter = ["status", "payment_status", "payment_method", "route", "pickup_method", "delivery_method",
                   "delivery_hub", "created_at"]
    search_fields = ["tracking_number", "sender_name", "sender_phone", "receiver_name", "receiver_phone", "order__number"]
    date_hierarchy = "created_at"
    raw_id_fields = ["sender", "order", "store"]
    filter_horizontal = ["order_items"]
    readonly_fields = ["tracking_number", "route", "charged_weight_kg", "delivery_fee", "pickup_fee",
                       "insurance_fee", "total", "paid_at", "delivered_at", "created_at", "updated_at", "status",
                       "order_cash", "cash_collected", "cash_handin", "business", "invoice"]
    inlines = [EventInline]
    actions = ["print_sheets", "cancel_parcels"]

    def has_dispatch_permission(self, request):
        return request.user.has_perm("parcels.dispatch_parcel")

    @admin.action(description="Print dispatch sheets for the selected parcels", permissions=["dispatch"])
    def print_sheets(self, request, queryset):
        from urllib.parse import urlencode

        from django.shortcuts import redirect
        from django.urls import reverse
        numbers = list(queryset.values_list("tracking_number", flat=True)[:100])
        return redirect(reverse("parcels:dispatch_sheets") + "?" + urlencode([("n", n) for n in numbers]))
    fieldsets = [
        (None, {"fields": ["tracking_number", "status", "rider", "sender", "order", "store", "order_items",
                           "business", "invoice"]}),
        ("Sender", {"fields": ["sender_name", "sender_phone", "sender_email", "pickup_method", "dropoff_hub",
                               "pickup_address", "pickup_city", "pickup_region"]}),
        ("Receiver", {"fields": ["receiver_name", "receiver_phone", "receiver_email", "delivery_method", "delivery_hub",
                                 "delivery_address", "delivery_city", "delivery_region", "instructions"]}),
        ("Parcel", {"fields": ["description", "size", "weight_kg", "fragile", "declared_value", "insured"]}),
        ("Price and payment", {"fields": ["route", "charged_weight_kg", "delivery_fee", "pickup_fee", "insurance_fee",
                                          "total", "payment_method", "payment_status", "paid_at", "order_cash",
                                          "cash_collected", "cash_collected_by", "cash_officer", "cash_handin"]}),
        ("Delivery", {"fields": ["received_by", "proof_photo", "delivered_at", "created_at", "updated_at"]}),
    ]

    @admin.action(description="Cancel selected parcels (before collection)")
    def cancel_parcels(self, request, queryset):
        done = 0
        for parcel in queryset:
            try:
                services.cancel(parcel, by=request.user, reason="Cancelled by Wanzam.")
                done += 1
            except ValueError:
                pass
        self.message_user(request, f"{done} parcel(s) cancelled. Parcels already collected can't be cancelled.",
                          messages.SUCCESS if done else messages.WARNING)


@admin.register(BusinessAccount)
class BusinessAccountAdmin(admin.ModelAdmin):
    list_display = ["name", "contact_name", "phone", "status", "credit_limit", "owed_now", "created_at"]
    list_filter = ["status"]
    search_fields = ["name", "contact_name", "email", "phone"]
    filter_horizontal = ["members"]
    actions = ["approve", "suspend"]

    @admin.display(description="owed")
    def owed_now(self, obj):
        return obj.owed()

    @admin.action(description="Approve selected accounts")
    def approve(self, request, queryset):
        n = queryset.update(status=BusinessAccount.Status.APPROVED)
        self.message_user(request, f"{n} account(s) approved.")

    @admin.action(description="Suspend selected accounts (no new parcels on account)")
    def suspend(self, request, queryset):
        n = queryset.update(status=BusinessAccount.Status.SUSPENDED)
        self.message_user(request, f"{n} account(s) suspended.")


class InvoiceParcelInline(admin.TabularInline):
    model = Parcel
    fk_name = "invoice"
    extra = 0
    can_delete = False
    fields = readonly_fields = ["tracking_number", "created_at", "pickup_city", "delivery_city", "status", "total"]

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = ["number", "account", "period_start", "amount", "due_date", "status", "paid_at"]
    list_filter = ["status", "period_start"]
    search_fields = ["number", "account__name", "payment_reference"]
    readonly_fields = ["number", "account", "period_start", "period_end", "amount", "issued_at", "due_date",
                       "status", "paid_at"]
    fields = readonly_fields + ["payment_reference"]
    inlines = [InvoiceParcelInline]
    actions = ["mark_paid", "resend"]

    def has_add_permission(self, request):
        return False  # made by `make_invoices` (automatically on the 1st)

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description="Mark selected invoices as paid (their parcels become paid)")
    def mark_paid(self, request, queryset):
        n = sum(1 for inv in queryset if inv.mark_paid())
        self.message_user(request, f"{n} invoice(s) marked paid.")

    @admin.action(description="Email selected invoices to the business again")
    def resend(self, request, queryset):
        from .invoicing import send_invoice

        for inv in queryset:
            send_invoice(inv.pk)
        self.message_user(request, f"{queryset.count()} invoice(s) sent.")

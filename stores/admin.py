from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import admin, messages
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse

from orders.models import OrderItem

from . import payouts
from .models import Payout, PosSale, PosSaleItem, Store


@admin.register(Store)
class StoreAdmin(admin.ModelAdmin):
    list_display = ["name", "owner", "city", "status", "product_count", "created_at"]
    fieldsets = [
        (None, {"fields": ["owner", "name", "slug", "status", "tagline", "description", "logo", "phone", "email", "city"]}),
        ("Payout details (set by the vendor)", {"fields": ["payout_method", "momo_network", "bank_name",
                                                           "account_name", "account_number"]}),
    ]
    list_filter = ["status", "city"]
    search_fields = ["name", "owner__email", "phone"]
    prepopulated_fields = {"slug": ["name"]}
    raw_id_fields = ["owner"]
    actions = ["approve", "suspend"]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_products=Count("products"))

    @admin.display(ordering="_products", description="products")
    def product_count(self, obj):
        return obj._products

    @admin.action(description="Approve selected stores")
    def approve(self, request, queryset):
        n = queryset.update(status=Store.Status.APPROVED)
        self.message_user(request, f"{n} store(s) approved.")

    @admin.action(description="Suspend selected stores (hides their products)")
    def suspend(self, request, queryset):
        n = queryset.update(status=Store.Status.SUSPENDED)
        self.message_user(request, f"{n} store(s) suspended.")


class PayoutItemInline(admin.TabularInline):
    model = OrderItem
    fk_name = "payout"
    extra = 0
    can_delete = False
    fields = readonly_fields = ["order", "product_name", "quantity", "line_total", "commission", "delivered_at"]
    verbose_name = "item paid for"
    verbose_name_plural = "items paid for"

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Payout)
class PayoutAdmin(admin.ModelAdmin):
    """Payouts are made from the Balances page, which works out the amount; here they can only be viewed."""

    list_display = ["store", "amount", "method", "reference", "paid_at", "recorded_by"]
    list_filter = ["method", "paid_at"]
    search_fields = ["store__name", "reference"]
    date_hierarchy = "paid_at"
    readonly_fields = ["store", "amount", "method", "paid_to", "reference", "paid_at", "recorded_by", "created_at"]
    fields = readonly_fields + ["note"]
    inlines = [PayoutItemInline]
    change_list_template = "admin/stores/payout/change_list.html"

    def has_add_permission(self, request):
        return False  # use "Balances / pay vendors"

    def has_delete_permission(self, request, obj=None):
        return False  # keep the record; the items stay marked as paid

    def get_urls(self):
        return [
            path("balances/", self.admin_site.admin_view(self.balances_view), name="stores_payout_balances"),
            path("pay/<int:store_id>/", self.admin_site.admin_view(self.pay_view), name="stores_payout_pay"),
        ] + super().get_urls()

    def _can_pay(self, request):
        return request.user.has_perm("stores.add_payout")

    def balances_view(self, request):
        owed = payouts.owed_by_store()
        stores = {s.pk: s for s in Store.objects.filter(pk__in=owed)}
        rows = sorted(
            ({"store": stores[pk], "amount": amount, "items": n} for pk, (amount, n) in owed.items() if pk in stores),
            key=lambda r: -r["amount"],
        )
        return TemplateResponse(request, "admin/stores/payout/balances.html", {
            **self.admin_site.each_context(request), "opts": self.model._meta, "title": "Vendor balances",
            "rows": rows, "total": sum((r["amount"] for r in rows), Decimal(0)),
            "hold_days": settings.PAYOUT_HOLD_DAYS, "can_pay": self._can_pay(request),
        })

    def pay_view(self, request, store_id):
        if not self._can_pay(request):
            messages.error(request, "You don't have permission to record payouts.")
            return redirect("admin:stores_payout_balances")
        store = get_object_or_404(Store, pk=store_id)
        items = list(payouts.payable_items(store).select_related("order"))
        amount = sum((i.vendor_earning for i in items), Decimal(0))
        default_method = store.payout_method or Payout.Method.MOMO
        if request.method == "POST":
            try:
                expected = Decimal(request.POST.get("expected_amount", ""))
            except InvalidOperation:
                expected = None
            method = request.POST.get("method")
            if method not in Payout.Method.values:
                messages.error(request, "Choose how the vendor was paid.")
            else:
                try:
                    payout = payouts.record_payout(
                        store, method=method, reference=request.POST.get("reference", ""),
                        note=request.POST.get("note", ""), by=request.user, expected_amount=expected,
                    )
                except payouts.PayoutError as exc:
                    messages.error(request, str(exc))
                    return redirect("admin:stores_payout_pay", store_id=store.pk)
                messages.success(request, f"Recorded {payout.amount} paid to {store.name}. They've been notified.")
                return redirect(reverse("admin:stores_payout_change", args=[payout.pk]))
            default_method = method or default_method
        return TemplateResponse(request, "admin/stores/payout/pay.html", {
            **self.admin_site.each_context(request), "opts": self.model._meta, "title": f"Pay {store.name}",
            "store": store, "items": items, "amount": amount, "methods": Payout.Method.choices,
            "default_method": default_method,
        })


class PosSaleItemInline(admin.TabularInline):
    model = PosSaleItem
    extra = 0
    can_delete = False
    fields = readonly_fields = ["name", "unit_price", "quantity", "line_total"]

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(PosSale)
class PosSaleAdmin(admin.ModelAdmin):
    """Vendors' in-store sales, for reference. Vendors void their own sales; staff only look."""

    list_display = ["number", "store", "total", "payment_method", "created_at", "voided_at"]
    list_filter = ["payment_method", ("voided_at", admin.EmptyFieldListFilter), "created_at"]
    search_fields = ["number", "store__name", "reference"]
    date_hierarchy = "created_at"
    inlines = [PosSaleItemInline]
    readonly_fields = [f.name for f in PosSale._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

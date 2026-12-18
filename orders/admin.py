from urllib.parse import urlencode

from django.contrib import admin, messages
from django.shortcuts import redirect
from django.urls import reverse

from . import notifications
from .models import Coupon, DeliveryRate, Order, OrderItem


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    can_delete = False
    fields = ["product_name", "store", "unit_price", "quantity", "line_total", "commission", "status"]
    readonly_fields = ["product_name", "store", "unit_price", "quantity", "line_total", "commission"]


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ["number", "full_name", "phone", "total", "payment_method", "payment_status", "status", "created_at"]
    list_filter = ["status", "payment_status", "payment_method", "created_at"]
    search_fields = ["number", "full_name", "email", "phone"]
    readonly_fields = ["number", "user", "subtotal", "shipping", "coupon", "coupon_code", "discount", "total",
                       "paid_at", "created_at", "updated_at"]
    date_hierarchy = "created_at"
    inlines = [OrderItemInline]
    actions = ["print_sheets", "mark_paid", "cancel_orders"]

    @admin.action(description="Print delivery sheets for the selected orders")
    def print_sheets(self, request, queryset):
        numbers = list(queryset.values_list("number", flat=True)[:100])
        return redirect(reverse("orders:delivery_sheets") + "?" + urlencode([("n", n) for n in numbers]))

    @admin.action(description="Mark selected orders as paid (e.g. cash received)")
    def mark_paid(self, request, queryset):
        n = sum(1 for order in queryset if order.mark_paid())
        self.message_user(request, f"{n} order(s) marked paid.")

    @admin.action(description="Cancel selected orders and restock")
    def cancel_orders(self, request, queryset):
        n = 0
        for order in queryset.exclude(status=Order.Status.CANCELLED):
            try:
                order.cancel()
            except ValueError as exc:  # the vendor was already paid for some items
                self.message_user(request, str(exc), level=messages.ERROR)
                continue
            notifications.order_cancelled(order, by_customer=False)
            n += 1
        self.message_user(request, f"{n} order(s) cancelled.")


@admin.register(DeliveryRate)
class DeliveryRateAdmin(admin.ModelAdmin):
    list_display = ["region", "fee", "included_kg", "per_extra_kg", "free_over", "estimate"]
    list_editable = ["fee", "included_kg", "per_extra_kg", "free_over", "estimate"]

    def changelist_view(self, request, extra_context=None):
        d = DeliveryRate.default_rate()
        extra_context = {**(extra_context or {}), "title": (
            f"Delivery fees by region and weight (regions not listed: {d.fee} up to {d.included_kg:g} kg, "
            f"then {d.per_extra_kg} per extra kg; free from {d.free_over})"
        )}
        return super().changelist_view(request, extra_context)


@admin.register(Coupon)
class CouponAdmin(admin.ModelAdmin):
    list_display = ["code", "kind", "value", "min_subtotal", "starts_at", "ends_at", "uses", "is_active"]
    list_filter = ["is_active", "kind"]
    list_editable = ["is_active"]
    search_fields = ["code", "description"]
    readonly_fields = ["uses", "created_at"]
    fieldsets = [
        (None, {"fields": ["code", "description", "is_active"]}),
        ("Discount", {"fields": ["kind", "value", "max_discount", "min_subtotal"],
                      "description": "The marketplace pays for coupon discounts: vendors still earn their full share."}),
        ("When and how often", {"fields": ["starts_at", "ends_at", "max_uses", "max_uses_per_customer",
                                           "first_order_only", "uses", "created_at"]}),
    ]

    @admin.display(description="used")
    def uses(self, obj):
        used = obj.times_used
        return f"{used} / {obj.max_uses}" if obj.max_uses is not None else used

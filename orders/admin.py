from django.contrib import admin

from . import notifications
from .models import Order, OrderItem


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
    readonly_fields = ["number", "user", "subtotal", "shipping", "total", "paid_at", "created_at", "updated_at"]
    date_hierarchy = "created_at"
    inlines = [OrderItemInline]
    actions = ["mark_paid", "cancel_orders"]

    @admin.action(description="Mark selected orders as paid (e.g. cash received)")
    def mark_paid(self, request, queryset):
        n = sum(1 for order in queryset if order.mark_paid())
        self.message_user(request, f"{n} order(s) marked paid.")

    @admin.action(description="Cancel selected orders and restock")
    def cancel_orders(self, request, queryset):
        n = 0
        for order in queryset.exclude(status=Order.Status.CANCELLED):
            order.cancel()
            notifications.order_cancelled(order, by_customer=False)
            n += 1
        self.message_user(request, f"{n} order(s) cancelled.")

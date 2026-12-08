from django.contrib import admin
from django.db.models import Count

from .models import Store


@admin.register(Store)
class StoreAdmin(admin.ModelAdmin):
    list_display = ["name", "owner", "city", "status", "product_count", "created_at"]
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

from django.contrib import admin

from .models import Payment


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ["reference", "order", "parcel", "amount", "currency", "channel", "status", "created_at"]
    list_filter = ["status", "channel", "provider"]
    search_fields = ["reference", "order__number", "parcel__tracking_number"]
    readonly_fields = [f.name for f in Payment._meta.fields]

    def has_add_permission(self, request):
        return False

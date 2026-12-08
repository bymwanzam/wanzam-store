from django.contrib import admin, messages

from . import services
from .models import Hub, Parcel, ParcelEvent, Rate, Rider


@admin.register(Rate)
class RateAdmin(admin.ModelAdmin):
    list_display = ["route", "base_fee", "included_kg", "per_extra_kg", "eta"]
    list_editable = ["base_fee", "included_kg", "per_extra_kg", "eta"]


@admin.register(Hub)
class HubAdmin(admin.ModelAdmin):
    list_display = ["name", "city", "region", "phone", "opening_hours", "is_active"]
    list_filter = ["region", "is_active"]
    list_editable = ["is_active"]


@admin.register(Rider)
class RiderAdmin(admin.ModelAdmin):
    list_display = ["user", "city", "vehicle", "is_active"]
    list_filter = ["city", "is_active"]
    autocomplete_fields = ["user"]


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
    list_filter = ["status", "payment_status", "payment_method", "route", "pickup_method", "created_at"]
    search_fields = ["tracking_number", "sender_name", "sender_phone", "receiver_name", "receiver_phone", "order__number"]
    date_hierarchy = "created_at"
    raw_id_fields = ["sender", "order", "store"]
    filter_horizontal = ["order_items"]
    readonly_fields = ["tracking_number", "route", "charged_weight_kg", "delivery_fee", "pickup_fee",
                       "insurance_fee", "total", "paid_at", "delivered_at", "created_at", "updated_at", "status"]
    inlines = [EventInline]
    actions = ["cancel_parcels"]
    fieldsets = [
        (None, {"fields": ["tracking_number", "status", "rider", "sender", "order", "store", "order_items"]}),
        ("Sender", {"fields": ["sender_name", "sender_phone", "sender_email", "pickup_method", "dropoff_hub",
                               "pickup_address", "pickup_city", "pickup_region"]}),
        ("Receiver", {"fields": ["receiver_name", "receiver_phone", "receiver_email", "delivery_address",
                                 "delivery_city", "delivery_region", "instructions"]}),
        ("Parcel", {"fields": ["description", "size", "weight_kg", "fragile", "declared_value", "insured"]}),
        ("Price and payment", {"fields": ["route", "charged_weight_kg", "delivery_fee", "pickup_fee", "insurance_fee",
                                          "total", "payment_method", "payment_status", "paid_at", "cash_collected_by"]}),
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

from django.contrib import admin
from django.http import HttpResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.html import format_html

from .models import Banner, ContactPhone, HelpTopic, NewsletterSubscriber, SiteSettings


@admin.register(Banner)
class BannerAdmin(admin.ModelAdmin):
    list_display = ["preview", "title", "sort_order", "is_active", "showing", "starts_at", "ends_at"]
    list_display_links = ["preview", "title"]
    list_editable = ["sort_order", "is_active"]
    list_filter = ["is_active"]
    search_fields = ["title", "subtitle"]
    readonly_fields = ["preview_large", "created_at"]
    fieldsets = [
        ("Words", {"fields": ["eyebrow", "title", "subtitle", "show_text"]}),
        ("Images", {"fields": ["image", "image_mobile", "preview_large"]}),
        ("Buttons", {"fields": [("button_text", "button_url"), ("second_button_text", "second_button_url")]}),
        ("When", {"fields": ["is_active", "sort_order", "starts_at", "ends_at", "created_at"]}),
    ]

    @admin.display(description="Image")
    def preview(self, obj):
        if not obj.image:
            return format_html('<span title="{}" style="display:inline-block;width:120px;height:45px;border-radius:6px;'
                               'background:linear-gradient(135deg,#ec407a,#ff9800)"></span>', "Brand colours")
        return format_html('<img src="{}" alt="" style="width:120px;height:45px;object-fit:cover;border-radius:6px">',
                           obj.image.url)

    @admin.display(description="Preview")
    def preview_large(self, obj):
        if not obj.image:
            return "No image yet."
        return format_html('<img src="{}" alt="" style="max-width:600px;width:100%;border-radius:8px">', obj.image.url)

    @admin.display(description="On the site now", boolean=True)
    def showing(self, obj):
        now = timezone.now()
        return bool(obj.is_active and (not obj.starts_at or obj.starts_at <= now) and (not obj.ends_at or obj.ends_at > now))


class ContactPhoneInline(admin.TabularInline):
    model = ContactPhone
    extra = 1
    fields = ["label", "number", "is_whatsapp", "sort_order", "is_active"]
    verbose_name = "phone number"
    verbose_name_plural = "Contact phone numbers (they rotate in the contact carousel)"


@admin.register(SiteSettings)
class SiteSettingsAdmin(admin.ModelAdmin):
    """One settings page: opening the list goes straight to it."""

    inlines = [ContactPhoneInline]

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        for name in ("tagline", "address", "copyright_text"):
            form.base_fields[name].widget.attrs.update({"style": "width:100%;max-width:640px"})
        return form
    readonly_fields = ["logo_preview", "updated_at"]
    fieldsets = [
        ("Website", {"fields": ["site_name", "logo", "logo_preview", "show_name_with_logo", "tagline"]}),
        ("Contact", {"fields": ["contact_email", "whatsapp", "address", "opening_hours"],
                     "description": "Add the phone numbers at the bottom of this page."}),
        ("Footer", {"fields": ["copyright_text", ("designed_by", "designed_by_url"), "updated_at"]}),
        ("Seasonal look", {"fields": ["seasonal_theme"]}),
        ("Popups", {"fields": ["welcome_popup"]}),
        ("Website chat", {"fields": ["site_chat"],
                          "description": "Answer chats at Admin › Website chats. New chats are texted to "
                                         "ORDER_NOTIFICATION_PHONES and emailed to ORDER_NOTIFICATION_EMAILS."}),
        ("Live chat (tawk.to)", {"fields": ["live_chat_link", "live_chat_days", ("live_chat_opens", "live_chat_closes")],
                                 "description": "Customers see the chat button only during these hours, when your chat "
                                                "staff are on duty. Staff accounts never see it."}),
        ("Data protection (Act 843)", {"fields": ["dpc_registration"]}),
    ]

    def has_add_permission(self, request):
        return not SiteSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        obj, _ = SiteSettings.objects.get_or_create(pk=1)
        return redirect("admin:core_sitesettings_change", obj.pk)

    @admin.display(description="Logo preview")
    def logo_preview(self, obj):
        if not obj.logo:
            return format_html('<span style="display:inline-grid;place-items:center;width:56px;height:56px;border-radius:16px;'
                               'color:#fff;font-weight:800;font-size:1.4rem;background:linear-gradient(135deg,#ec407a,#ff9800)">{}</span>'
                               ' &nbsp;No logo yet: the first letter of the name is used.', obj.initial)
        return format_html('<img src="{}" alt="" style="max-height:80px;max-width:240px;border-radius:12px">', obj.logo.url)


@admin.register(HelpTopic)
class HelpTopicAdmin(admin.ModelAdmin):
    """The Help Center page and the header's Help menu. Write it the way you'd explain it on the phone."""
    list_display = ["title", "sort_order", "is_active"]
    list_editable = ["sort_order", "is_active"]
    prepopulated_fields = {"slug": ["title"]}


@admin.register(NewsletterSubscriber)
class NewsletterSubscriberAdmin(admin.ModelAdmin):
    list_display = ["email", "is_active", "created_at", "unsubscribed_at"]
    list_filter = ["is_active", "created_at"]
    search_fields = ["email"]
    readonly_fields = ["token", "created_at", "unsubscribed_at"]
    actions = ["export_csv"]

    @admin.action(description="Download the selected subscribed emails (CSV)")
    def export_csv(self, request, queryset):
        import csv
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="newsletter-subscribers.csv"'
        writer = csv.writer(response)
        writer.writerow(["email", "signed up"])
        for sub in queryset.filter(is_active=True):
            writer.writerow([sub.email, sub.created_at.date().isoformat()])
        return response

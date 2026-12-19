from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from .models import Conversation, Message


class MessageInline(admin.TabularInline):
    model = Message
    extra = 0
    fields = ["created_at", "from_staff", "staff", "body"]
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ["name", "phone", "user", "status", "staff_unread", "last_message_at", "reply_link"]
    list_filter = ["status", "staff_unread"]
    search_fields = ["name", "phone", "user__email", "messages__body"]
    readonly_fields = ["user", "page", "created_at", "last_message_at", "customer_seen_at", "team_notified_at",
                       "customer_texted_at"]
    fields = ["name", "phone", "status", "staff_unread"] + readonly_fields
    inlines = [MessageInline]

    @admin.display(description="")
    def reply_link(self, obj):
        return format_html('<a href="{}">Open chat →</a>', reverse("chat:conversation", args=[obj.pk]))

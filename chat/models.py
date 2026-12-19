import uuid

from django.conf import settings
from django.db import models
from django.urls import reverse


class Conversation(models.Model):
    """One customer's chat with the team, from the chat window on the website."""

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"

    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="chats")
    name = models.CharField(max_length=80)
    phone = models.CharField(max_length=30, blank=True, help_text="Texted when the team replies, if given.")
    page = models.CharField("started on page", max_length=300, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    staff_unread = models.BooleanField(default=True, help_text="The customer wrote something nobody has read yet.")
    customer_seen_at = models.DateTimeField(null=True, blank=True)
    team_notified_at = models.DateTimeField(null=True, blank=True)
    customer_texted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_message_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-last_message_at"]
        permissions = [("answer_chat", "Can answer website chats")]

    def __str__(self):
        return f"Chat with {self.name} ({self.created_at:%d %b %Y})"

    def get_absolute_url(self):
        return reverse("chat:conversation", args=[self.pk])


class Message(models.Model):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="messages")
    from_staff = models.BooleanField(default=False)
    staff = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="+")
    body = models.TextField(max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]

    def __str__(self):
        return self.body[:60]

    def as_json(self):
        return {"id": self.pk, "staff": self.from_staff, "body": self.body,
                "who": (self.staff.first_name or "Team") if self.from_staff and self.staff else
                       ("Team" if self.from_staff else "You"),
                "at": self.created_at.isoformat()}

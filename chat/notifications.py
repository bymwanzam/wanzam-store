"""Tell the team about new chat messages, and tell a customer who left the page that we replied."""
import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.urls import reverse
from django.utils import timezone

from core import sms
from core.models import SiteSettings
from core.tasks import run_later

log = logging.getLogger(__name__)

TEAM_EVERY = timedelta(minutes=30)      # at most one alert per chat in this time
CUSTOMER_AWAY = timedelta(minutes=2)    # customer hasn't had the chat open for this long
CUSTOMER_EVERY = timedelta(hours=2)


def customer_wrote(conversation):
    now = timezone.now()
    if conversation.team_notified_at and now - conversation.team_notified_at < TEAM_EVERY:
        return
    conversation.team_notified_at = now
    conversation.save(update_fields=["team_notified_at"])
    run_later("chat.notifications.send_team_alert", conversation.pk)


def staff_replied(conversation):
    now = timezone.now()
    if not conversation.phone:
        return
    if conversation.customer_seen_at and now - conversation.customer_seen_at < CUSTOMER_AWAY:
        return  # they're on the site and will see it in the chat window
    if conversation.customer_texted_at and now - conversation.customer_texted_at < CUSTOMER_EVERY:
        return
    conversation.customer_texted_at = now
    conversation.save(update_fields=["customer_texted_at"])
    run_later("chat.notifications.send_customer_text", conversation.pk)


def send_team_alert(conversation_id):
    from .models import Conversation
    c = Conversation.objects.get(pk=conversation_id)
    last = c.messages.filter(from_staff=False).last()
    link = settings.SITE_URL + reverse("chat:conversation", args=[c.pk])
    name = SiteSettings.name()
    text = f"{name}: new website chat from {c.name}: \"{sms.shorten(last.body if last else '', 60)}\" Reply: {link}"
    for phone in settings.ORDER_NOTIFICATION_PHONES:
        sms.send(phone, text)
    if settings.ORDER_NOTIFICATION_EMAILS:
        try:
            send_mail(f"{name}: website chat from {c.name}",
                      f"{c.name} wrote:\n\n{last.body if last else ''}\n\nReply here: {link}\n",
                      settings.DEFAULT_FROM_EMAIL, settings.ORDER_NOTIFICATION_EMAILS)
        except Exception:  # noqa: BLE001 - an email problem must not break the chat
            log.exception("Could not email chat alert for %s", c.pk)


def send_customer_text(conversation_id):
    from .models import Conversation
    c = Conversation.objects.get(pk=conversation_id)
    sms.send(c.phone, f"{SiteSettings.name()}: we replied to your chat. Open {settings.SITE_URL} "
                      f"on the same phone or computer to read it.")

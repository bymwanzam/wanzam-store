from datetime import timedelta

from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from core import sms
from core.models import SiteSettings

from .models import Conversation, Message


@override_settings(SMS_BACKEND="locmem", ORDER_NOTIFICATION_PHONES=["0240000009"], ORDER_NOTIFICATION_EMAILS=[],
                   SITE_URL="https://shop.test")
class ChatTests(TestCase):
    def setUp(self):
        sms.outbox.clear()
        cache.clear()
        self.agent = User.objects.create_user("agent@x.com", "pw-12345!", first_name="Kojo", is_staff=True)
        self.agent.user_permissions.add(Permission.objects.get(codename="answer_chat"))

    def send(self, body, client=None, **extra):
        client = client or self.client
        with self.captureOnCommitCallbacks(execute=True):
            return client.post(reverse("chat:send"), {"body": body, **extra})

    def poll(self, after=0, open_=True, client=None):
        client = client or self.client
        return (client or self.client).get(reverse("chat:messages"), {"after": after, "open": "1" if open_ else ""}).json()

    def reply(self, c, body):
        team = self.client_class()
        team.force_login(self.agent)
        with self.captureOnCommitCallbacks(execute=True):
            return team.post(reverse("chat:conversation", args=[c.pk]), {"body": body})

    def test_widget_shows_for_customers_not_staff(self):
        self.assertContains(self.client.get(reverse("core:home")), 'id="wc"')
        self.client.force_login(self.agent)
        self.assertNotContains(self.client.get(reverse("core:home")), 'id="wc"')

    def test_can_be_switched_off(self):
        site, _ = SiteSettings.objects.get_or_create(pk=1)
        site.site_chat = False
        site.save()
        cache.clear()
        self.assertNotContains(self.client.get(reverse("core:home")), 'id="wc"')

    def test_first_message_needs_a_name(self):
        resp = self.send("Hi")
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(Conversation.objects.exists())

    def test_customer_chats_and_team_is_alerted_once(self):
        resp = self.send("Is the blender in stock?", name="Ama", phone="0241112223", page="/product/blender/")
        self.assertEqual(resp.status_code, 200)
        c = Conversation.objects.get()
        self.assertEqual((c.name, c.phone, c.page, c.staff_unread), ("Ama", "0241112223", "/product/blender/", True))
        self.assertEqual(len(sms.outbox), 1)
        self.assertIn("new website chat from Ama", sms.outbox[0]["message"])
        self.assertIn(f"https://shop.test/chat/team/{c.pk}/", sms.outbox[0]["message"])
        self.send("Hello?")  # same chat, no second alert within 30 minutes
        self.assertEqual(Conversation.objects.count(), 1)
        self.assertEqual(c.messages.count(), 2)
        self.assertEqual(len(sms.outbox), 1)

    def test_team_reply_reaches_the_customer(self):
        self.send("Hi", name="Ama")
        c = Conversation.objects.get()
        self.reply(c, "Hello Ama, yes it is.")
        data = self.poll()
        self.assertEqual([m["body"] for m in data["messages"]], ["Hi", "Hello Ama, yes it is."])
        self.assertEqual(data["messages"][1]["who"], "Kojo")
        self.assertEqual(self.poll(after=data["messages"][1]["id"])["messages"], [])
        c.refresh_from_db()
        self.assertFalse(c.staff_unread)

    def test_unread_badge_while_closed(self):
        self.send("Hi", name="Ama")
        c = Conversation.objects.get()
        Conversation.objects.filter(pk=c.pk).update(customer_seen_at=timezone.now() - timedelta(seconds=5))
        self.reply(c, "Hello!")
        self.assertEqual(self.poll(open_=False)["unread"], 1)
        self.poll(open_=True)
        self.assertEqual(self.poll(open_=False)["unread"], 0)

    def test_customer_who_left_gets_a_text(self):
        self.send("Hi", name="Ama", phone="0241112223")
        c = Conversation.objects.get()
        sms.outbox.clear()
        self.reply(c, "Still there?")  # just wrote: they're on the site, no text
        self.assertEqual(sms.outbox, [])
        Conversation.objects.filter(pk=c.pk).update(customer_seen_at=timezone.now() - timedelta(minutes=10))
        self.reply(c, "We replied")
        self.assertEqual(len(sms.outbox), 1)
        self.assertIn("we replied to your chat", sms.outbox[0]["message"])
        self.reply(c, "Another")  # not again for 2 hours
        self.assertEqual(len(sms.outbox), 1)

    def test_other_visitors_cannot_see_the_chat(self):
        self.send("My secret question", name="Ama")
        other = self.client_class()
        self.assertEqual(self.poll(client=other)["messages"], [])

    def test_signed_in_customer_needs_no_name_and_keeps_chat_across_devices(self):
        ama = User.objects.create_user("ama@x.com", "pw-12345!", first_name="Ama", last_name="Mensah")
        self.client.force_login(ama)
        self.send("Hi")
        c = Conversation.objects.get()
        self.assertEqual((c.name, c.user), ("Ama Mensah", ama))
        phone = self.client_class()
        phone.force_login(ama)
        self.assertEqual(len(self.poll(client=phone)["messages"]), 1)

    def test_team_pages_need_permission(self):
        self.send("Hi", name="Ama")
        c = Conversation.objects.get()
        shopper = User.objects.create_user("s@x.com", "pw-12345!")
        self.client.force_login(shopper)
        self.assertEqual(self.client.get(reverse("chat:inbox")).status_code, 302)
        self.assertEqual(self.client.get(reverse("chat:conversation", args=[c.pk])).status_code, 302)
        self.client.force_login(self.agent)
        self.assertContains(self.client.get(reverse("chat:inbox")), "Ama")
        self.assertContains(self.client.get(reverse("chat:conversation", args=[c.pk])), "Hi")

    def test_long_and_fast_messages_are_refused(self):
        self.assertEqual(self.send("x" * 1001, name="Ama").status_code, 400)
        for _ in range(12):
            self.send("hi", name="Ama")
        self.assertEqual(self.send("one more").status_code, 429)
        self.assertEqual(Message.objects.count(), 12)

    def test_closed_chat_reopens_when_customer_writes(self):
        self.send("Hi", name="Ama")
        c = Conversation.objects.get()
        team = self.client_class()
        team.force_login(self.agent)
        team.post(reverse("chat:conversation", args=[c.pk]), {"close": "1"})
        c.refresh_from_db()
        self.assertEqual(c.status, "closed")
        self.send("One more thing")
        c.refresh_from_db()
        self.assertEqual((c.status, c.staff_unread), ("open", True))

    def test_admin_dashboard_shows_waiting_chats(self):
        self.send("Hi", name="Ama")
        admin = User.objects.create_superuser("boss@x.com", "pw-12345!")
        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse("admin:index")), "website chat waiting for a reply")

    def test_hidden_while_a_tawk_link_is_set(self):
        site, _ = SiteSettings.objects.get_or_create(pk=1)
        site.live_chat_link = "https://tawk.to/chat/64f1a2b3c4d5e6f7a8b9c0d1/1h9abcdef"
        site.save()
        cache.clear()
        self.assertNotContains(self.client.get(reverse("core:home")), 'id="wc"')

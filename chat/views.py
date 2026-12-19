from django.contrib import messages as flash
from django.contrib.auth.decorators import user_passes_test
from django.core.cache import cache
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.sms import normalize_phone

from . import notifications
from .models import Conversation, Message

SESSION_KEY = "chat_token"
MAX_LEN = 1000
RATE_LIMIT, RATE_WINDOW = 12, 300  # messages per 5 minutes per visitor


def _visitor_conversation(request):
    token = request.session.get(SESSION_KEY)
    if token:
        c = Conversation.objects.filter(token=token).first()
        if c:
            return c
    if request.user.is_authenticated:
        return request.user.chats.filter(status=Conversation.Status.OPEN).first()
    return None


def _after(request):
    try:
        return int(request.GET.get("after") or 0)
    except ValueError:
        return 0


def visitor_messages(request):
    """The chat window asks for new messages (and the unread count while it's closed)."""
    c = _visitor_conversation(request)
    if not c:
        return JsonResponse({"messages": [], "unread": 0})
    new = c.messages.filter(pk__gt=_after(request)).select_related("staff")
    if request.GET.get("open") == "1":
        Conversation.objects.filter(pk=c.pk).update(customer_seen_at=timezone.now())
        unread = 0
    else:
        unread = c.messages.filter(from_staff=True, created_at__gt=c.customer_seen_at or c.created_at).count()
    return JsonResponse({"messages": [m.as_json() for m in new], "unread": unread})


@require_POST
def visitor_send(request):
    body = (request.POST.get("body") or "").strip()
    if not body:
        return JsonResponse({"error": "Type a message first."}, status=400)
    if len(body) > MAX_LEN:
        return JsonResponse({"error": f"Please keep messages under {MAX_LEN} characters."}, status=400)
    if not request.session.session_key:
        request.session.save()
    rate_key = f"chat:rate:{request.session.session_key}"
    sent = cache.get(rate_key, 0)
    if sent >= RATE_LIMIT:
        return JsonResponse({"error": "You're sending messages very quickly. Please wait a few minutes."}, status=429)

    c = _visitor_conversation(request)
    with transaction.atomic():
        if c is None:
            user = request.user if request.user.is_authenticated else None
            name = (request.POST.get("name") or "").strip()[:80] or (user.get_full_name() if user else "")
            if not name:
                return JsonResponse({"error": "Please tell us your name."}, status=400)
            phone = (request.POST.get("phone") or "").strip() or (user.phone if user else "")
            if phone and not normalize_phone(phone):
                return JsonResponse({"error": "That phone number doesn't look right."}, status=400)
            c = Conversation.objects.create(user=user, name=name, phone=phone[:30],
                                            page=(request.POST.get("page") or "")[:300])
        elif c.status == Conversation.Status.CLOSED:
            c.status = Conversation.Status.OPEN
        msg = Message.objects.create(conversation=c, body=body)
        c.last_message_at, c.staff_unread, c.customer_seen_at = msg.created_at, True, timezone.now()
        if request.user.is_authenticated and not c.user_id:
            c.user = request.user
        c.save()
        notifications.customer_wrote(c)
    request.session[SESSION_KEY] = str(c.token)
    cache.set(rate_key, sent + 1, RATE_WINDOW)
    return JsonResponse({"message": msg.as_json()})


# ---- Team side -----------------------------------------------------------------------

def _can_answer(user):
    return user.is_authenticated and user.is_staff and user.has_perm("chat.answer_chat")


team_only = user_passes_test(_can_answer, login_url="admin:login")


@team_only
def inbox(request):
    show = request.GET.get("show", "open")
    chats = Conversation.objects.all()
    if show != "all":
        chats = chats.filter(status=Conversation.Status.OPEN)
    chats = list(chats.prefetch_related("messages")[:200])
    for c in chats:
        msgs = list(c.messages.all())
        c.last = msgs[-1] if msgs else None
    return render(request, "chat/inbox.html", {"chats": chats, "show": show,
                                               "waiting": Conversation.objects.filter(staff_unread=True).count()})


@team_only
def conversation(request, pk):
    c = get_object_or_404(Conversation, pk=pk)
    if request.method == "POST":
        if "close" in request.POST or "reopen" in request.POST:
            c.status = Conversation.Status.CLOSED if "close" in request.POST else Conversation.Status.OPEN
            c.save(update_fields=["status"])
            return redirect("chat:inbox" if "close" in request.POST else c)
        body = (request.POST.get("body") or "").strip()[:MAX_LEN]
        if body:
            with transaction.atomic():
                msg = Message.objects.create(conversation=c, from_staff=True, staff=request.user, body=body)
                c.last_message_at, c.staff_unread, c.status = msg.created_at, False, Conversation.Status.OPEN
                c.save(update_fields=["last_message_at", "staff_unread", "status"])
                notifications.staff_replied(c)
        if request.headers.get("x-requested-with") == "fetch":
            return JsonResponse({"ok": True})
        return redirect(c)
    if c.staff_unread:
        Conversation.objects.filter(pk=c.pk).update(staff_unread=False)
    return render(request, "chat/conversation.html", {"c": c, "chat_messages": c.messages.select_related("staff")})


@team_only
def conversation_messages(request, pk):
    c = get_object_or_404(Conversation, pk=pk)
    new = c.messages.filter(pk__gt=_after(request)).select_related("staff")
    if new and any(not m.from_staff for m in new):
        Conversation.objects.filter(pk=c.pk).update(staff_unread=False)
    away = not c.customer_seen_at or (timezone.now() - c.customer_seen_at).total_seconds() > 60
    return JsonResponse({"messages": [m.as_json() for m in new], "customer_here": not away})


@team_only
def inbox_count(request):
    return JsonResponse({"waiting": Conversation.objects.filter(staff_unread=True).count()})

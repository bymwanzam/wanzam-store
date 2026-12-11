import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout

LAST_ACTIVITY_KEY = "_last_activity"
# The time is saved at most this often, so every page view doesn't rewrite the session.
SAVE_EVERY_SECONDS = 10


def idle_message():
    minutes = max(1, settings.IDLE_LOGOUT_SECONDS // 60)
    return f"For your security you were signed out after {minutes} minutes without activity. Please sign in again."


def end_idle_session(request):
    logout(request)
    messages.info(request, idle_message())


class IdleLogoutMiddleware:
    """Signs a person out when their last request was more than IDLE_LOGOUT_SECONDS ago.

    The page script (static/js/idle-timeout.js) warns first and signs out on time; this is the backstop for
    pages left open with the script off, or a computer that went to sleep. Requests sent by a page on its own
    (e.g. the parcel map refreshing) carry an "X-Background: 1" header and don't count as activity.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            now = int(time.time())
            last = request.session.get(LAST_ACTIVITY_KEY)
            # The grace covers the time not saved by SAVE_EVERY_SECONDS, so nobody is signed out early.
            if last is not None and now - last > settings.IDLE_LOGOUT_SECONDS + SAVE_EVERY_SECONDS:
                end_idle_session(request)
            elif request.headers.get("X-Background") != "1" and (last is None or now - last >= SAVE_EVERY_SECONDS):
                request.session[LAST_ACTIVITY_KEY] = now
        return self.get_response(request)

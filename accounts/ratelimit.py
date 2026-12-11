"""Simple attempt counters for sign-in and password reset, stored in Django's cache.

Each counter is a fixed window: it starts at the first attempt and expires `window`
seconds later. Identifiers (emails, IP addresses) are hashed before use as keys.
"""
import hashlib
from dataclasses import dataclass

from django.conf import settings
from django.core.cache import cache


@dataclass(frozen=True)
class Rule:
    name: str
    limit: int
    window: int  # seconds

    @property
    def minutes(self):
        return max(1, self.window // 60)


LOGIN_PER_ACCOUNT = Rule("login-account", 5, 15 * 60)
LOGIN_PER_IP = Rule("login-ip", 30, 15 * 60)
RESET_PER_EMAIL = Rule("reset-email", 3, 60 * 60)
RESET_PER_IP = Rule("reset-ip", 10, 60 * 60)
NEWSLETTER_PER_IP = Rule("newsletter-ip", 10, 60 * 60)


def client_ip(request):
    """The connecting address. Behind a proxy, set RATELIMIT_TRUST_X_FORWARDED_FOR=true."""
    if getattr(settings, "RATELIMIT_TRUST_X_FORWARDED_FOR", False):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


def _key(rule, ident):
    digest = hashlib.sha256(str(ident).strip().lower().encode()).hexdigest()[:32]
    return f"rl:{rule.name}:{digest}"


def count(rule, ident):
    return cache.get(_key(rule, ident), 0) if ident else 0


def is_blocked(rule, ident):
    return count(rule, ident) >= rule.limit


def hit(rule, ident):
    if not ident:
        return
    key = _key(rule, ident)
    cache.add(key, 0, rule.window)  # starts the window only if new
    try:
        cache.incr(key)
    except ValueError:  # expired between add and incr
        cache.set(key, 1, rule.window)


def clear(rule, ident):
    if ident:
        cache.delete(_key(rule, ident))

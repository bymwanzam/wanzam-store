"""Sign in with Google (OpenID Connect, authorization-code flow).

1. We send the visitor to Google with a random `state` and `nonce` kept in their session.
2. Google sends them back with a one-time `code`; we check `state`, then swap the code for an ID token
   by calling Google's token endpoint ourselves over HTTPS. A token received that way comes straight
   from Google, so its claims are checked (issuer, audience, expiry, nonce, verified email) rather than
   its signature, as the OpenID Connect spec allows.
"""
import base64
import json
import logging
import secrets
import time
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.urls import reverse

log = logging.getLogger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = {"https://accounts.google.com", "accounts.google.com"}
SESSION_KEY = "google_oauth"


class GoogleError(Exception):
    pass


def configured() -> bool:
    return bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)


def redirect_uri() -> str:
    """Fixed from SITE_URL so it always matches what is registered in Google Cloud."""
    return settings.SITE_URL + reverse("accounts:google_callback")


def start(session, next_url="", app="") -> str:
    """Remember state/nonce for this visitor and return Google's sign-in address.

    `app` is the Android app's secret for this sign-in (see accounts.views.app_login), or "".
    """
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    session[SESSION_KEY] = {"state": state, "nonce": nonce, "next": next_url, "app": app, "at": int(time.time())}
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": redirect_uri(),
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "prompt": "select_account",
    }
    return f"{AUTH_URL}?{urlencode(params)}"


def _claims(id_token: str) -> dict:
    try:
        payload = id_token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, ValueError):
        raise GoogleError("Google sent an unreadable sign-in token.")
    if not isinstance(claims, dict):
        raise GoogleError("Google sent an unreadable sign-in token.")
    return claims


def finish(session, *, state, code) -> dict:
    """Check the reply and return {sub, email, first_name, last_name, next}. Raises GoogleError."""
    saved = session.pop(SESSION_KEY, None)
    if not saved or not state or not secrets.compare_digest(str(saved.get("state", "")), state):
        raise GoogleError("That sign-in link has expired. Please try again.")
    if time.time() - saved.get("at", 0) > 600:
        raise GoogleError("That sign-in took too long. Please try again.")
    if not code:
        raise GoogleError("Google sign-in was cancelled.")
    try:
        resp = requests.post(TOKEN_URL, data={
            "code": code,
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "redirect_uri": redirect_uri(),
            "grant_type": "authorization_code",
        }, timeout=20)
    except requests.RequestException as exc:
        raise GoogleError("Could not reach Google. Please try again.") from exc
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if not resp.ok or not isinstance(body, dict) or not body.get("id_token"):
        log.warning("Google token exchange failed: HTTP %s %s", resp.status_code, body.get("error") if isinstance(body, dict) else "")
        raise GoogleError("Google sign-in failed. Please try again.")

    claims = _claims(body["id_token"])
    if claims.get("iss") not in ISSUERS or claims.get("aud") != settings.GOOGLE_CLIENT_ID:
        raise GoogleError("Google sign-in failed. Please try again.")
    if not isinstance(claims.get("exp"), (int, float)) or claims["exp"] < time.time():
        raise GoogleError("Google sign-in failed. Please try again.")
    if claims.get("nonce") != saved.get("nonce"):
        raise GoogleError("Google sign-in failed. Please try again.")
    if not claims.get("sub") or not claims.get("email"):
        raise GoogleError("Google didn't share your email address.")
    if claims.get("email_verified") not in (True, "true"):
        raise GoogleError("Your Google email address isn't verified yet.")
    return {
        "sub": str(claims["sub"]),
        "email": str(claims["email"]).strip().lower(),
        "first_name": str(claims.get("given_name") or "")[:150],
        "last_name": str(claims.get("family_name") or "")[:150],
        "next": saved.get("next") or "",
        "app": saved.get("app") or "",
    }

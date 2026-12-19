"""Paystack client: start a checkout, then ask Paystack directly whether it was paid.

Flow: we POST the amount to /transaction/initialize and get back an authorization_url; the customer
pays there (Mobile Money or card) and is sent back to our callback_url with ?reference=...
The callback can be faked, so the result is always confirmed with /transaction/verify/<reference>.
Paystack also posts a signed webhook (charge.success); it is only used as a nudge to verify.
"""
import hashlib
import hmac
import logging
import secrets
from decimal import Decimal

import requests
from django.conf import settings

log = logging.getLogger(__name__)

API_BASE = "https://api.paystack.co"

SUCCESS, FAILED, PENDING = "success", "failed", "pending"
FAILED_WORDS = {"failed", "reversed"}  # "abandoned"/"ongoing" mean the customer can still pay


class PaystackError(Exception):
    pass


def configured() -> bool:
    return bool(settings.PAYSTACK_SECRET_KEY)


def to_minor(amount) -> int:
    """GH₵ 120.50 -> 12050: Paystack wants the amount in pesewas."""
    minor = int((Decimal(amount) * 100).quantize(Decimal("1")))
    if minor <= 0:
        raise PaystackError("That amount can't be paid online.")
    return minor


def new_reference() -> str:
    return "BM" + secrets.token_hex(8).upper()


def _headers():
    return {"Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}", "Content-Type": "application/json"}


def _json(resp):
    try:
        body = resp.json()
    except ValueError:
        body = None
    return body if isinstance(body, dict) else {}


def initialize(*, reference, amount, email, callback_url, description="") -> str:
    """Create the checkout and return the Paystack page to send the customer to."""
    if not configured():
        raise PaystackError("Online payment is not set up.")
    if not email:
        raise PaystackError("Add an email address to your account to pay online.")
    payload = {
        "email": email,
        "amount": to_minor(amount),
        "currency": settings.CURRENCY,
        "reference": reference,
        "callback_url": callback_url,
        "metadata": {"description": description[:100]},
    }
    try:
        resp = requests.post(f"{API_BASE}/transaction/initialize", json=payload, headers=_headers(), timeout=30)
    except requests.RequestException as exc:
        log.warning("Paystack initialize failed for %s: %s", reference, exc)
        raise PaystackError("Could not reach Paystack. Please try again.") from exc
    body = _json(resp)
    url = (body.get("data") or {}).get("authorization_url") if isinstance(body.get("data"), dict) else None
    if resp.ok and body.get("status") is True and url:
        return url
    log.warning("Paystack refused initialize for %s: HTTP %s %s", reference, resp.status_code, body)
    raise PaystackError(str(body.get("message") or "Paystack could not start the payment.")[:200])


def verify(reference) -> dict:
    """Ask Paystack what happened to a transaction. Returns the reply as a dict."""
    if not configured():
        raise PaystackError("Online payment is not set up.")
    try:
        resp = requests.get(f"{API_BASE}/transaction/verify/{reference}", headers=_headers(), timeout=30)
    except requests.RequestException as exc:
        raise PaystackError("Could not reach Paystack.") from exc
    body = _json(resp)
    if resp.status_code >= 500 or (not body and not resp.ok):
        raise PaystackError(f"Paystack answered HTTP {resp.status_code}.")
    return body


def interpret(body: dict, reference: str) -> dict:
    """Turn a verify reply into {state, amount, channel, reason}. Anything unclear stays pending."""
    data = body.get("data") if isinstance(body.get("data"), dict) else {}
    word = str(data.get("status", "")).strip().lower()
    result = {
        "state": PENDING,
        "amount": None,
        "channel": str(data.get("channel") or "")[:30],
        "reason": str(data.get("gateway_response") or body.get("message") or "")[:200],
    }
    if str(data.get("reference") or "").strip() != reference:
        result["reason"] = "Paystack answered about a different transaction."
        return result
    amount = data.get("amount")
    if isinstance(amount, int) and not isinstance(amount, bool):
        result["amount"] = Decimal(amount) / 100
    if word == "success":
        if str(data.get("currency") or "").upper() != settings.CURRENCY.upper():
            result["reason"] = f"Paid in {data.get('currency')}, not {settings.CURRENCY}."
            result["amount"] = Decimal("-1")  # forces the amount check to fail
        result["state"] = SUCCESS
    elif word in FAILED_WORDS:
        result["state"] = FAILED
    return result


def valid_signature(raw_body: bytes, signature: str) -> bool:
    """Webhooks carry x-paystack-signature: HMAC-SHA512 of the body with our secret key."""
    if not configured() or not signature:
        return False
    expected = hmac.new(settings.PAYSTACK_SECRET_KEY.encode(), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature)

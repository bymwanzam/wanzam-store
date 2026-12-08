"""PaySwitch (theteller) client: start a checkout, then ask PaySwitch directly whether it was paid.

Flow: we POST the amount to PaySwitch's "initiate" endpoint and get back a checkout_url; the customer
pays there (Mobile Money or card) and is sent back to our redirect_url with ?transaction_id=...&code=...
The redirect can be faked, so the result is always confirmed with the status endpoint.
"""
import base64
import logging
import secrets
from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings

log = logging.getLogger(__name__)

TEST_INITIATE_URL = "https://checkout-test.theteller.net/initiate"  # test.theteller.net/checkout/initiate now redirects here
LIVE_INITIATE_URL = "https://checkout.theteller.net/initiate"
TEST_STATUS_URL = "https://test.theteller.net/v1.1/users/transactions/{transaction_id}/status"
LIVE_STATUS_URL = "https://prod.theteller.net/v1.1/users/transactions/{transaction_id}/status"

SUCCESS, FAILED, PENDING = "success", "failed", "pending"
APPROVED_CODE = "000"
FAILED_WORDS = {"declined", "failed", "failure", "cancelled", "canceled", "error", "expired", "rejected"}


class PaySwitchError(Exception):
    pass


def configured() -> bool:
    return bool(settings.PAYSWITCH_MERCHANT_ID and settings.PAYSWITCH_API_USER and settings.PAYSWITCH_API_KEY)


def initiate_url():
    return settings.PAYSWITCH_INITIATE_URL or (TEST_INITIATE_URL if settings.PAYSWITCH_TEST_MODE else LIVE_INITIATE_URL)


def status_url(transaction_id):
    template = settings.PAYSWITCH_STATUS_URL or (TEST_STATUS_URL if settings.PAYSWITCH_TEST_MODE else LIVE_STATUS_URL)
    return template.format(transaction_id=transaction_id)


def format_amount(amount) -> str:
    """GH₵ 120.50 -> "000000012050": PaySwitch wants the amount in pesewas, zero-padded to 12 digits."""
    minor = int((Decimal(amount) * 100).quantize(Decimal("1")))
    if minor <= 0 or minor >= 10**12:
        raise PaySwitchError("That amount can't be paid online.")
    return f"{minor:012d}"


def parse_amount(value):
    """Read the amount in a status reply. Returns cedis, or None when the format is unclear.

    "000000012050" (12 digits) is pesewas; "120.50" is cedis. A bare number like 12050 could be
    either, so it is not trusted.
    """
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    try:
        if text.isdigit() and len(text) == 12:
            return Decimal(text) / 100
        if "." in text:
            return Decimal(text).quantize(Decimal("0.01"))
    except InvalidOperation:
        pass
    return None


def new_transaction_id() -> str:
    """PaySwitch transaction ids are exactly 12 digits and must be unique per merchant."""
    return str(10**11 + secrets.randbelow(9 * 10**11))


def _headers():
    token = base64.b64encode(f"{settings.PAYSWITCH_API_USER}:{settings.PAYSWITCH_API_KEY}".encode()).decode()
    return {
        "Authorization": f"Basic {token}",
        "Content-Type": "application/json",
        "Cache-Control": "no-cache",
        "Merchant-Id": settings.PAYSWITCH_MERCHANT_ID,
    }


def _json(resp):
    try:
        body = resp.json()
    except ValueError:
        body = None
    return body if isinstance(body, dict) else {}


def _reason(body):
    """PaySwitch's "reason" is a sentence, or a dict of field errors like {"desc": "The description must..."}."""
    reason = body.get("reason") or body.get("description") or ""
    if isinstance(reason, dict):
        reason = " ".join(str(v) for v in reason.values())
    return str(reason)[:200]


def initiate(*, transaction_id, amount, description, email, redirect_url) -> str:
    """Create the checkout and return the PaySwitch page to send the customer to."""
    if not configured():
        raise PaySwitchError("Online payment is not set up.")
    payload = {
        "merchant_id": settings.PAYSWITCH_MERCHANT_ID,
        "transaction_id": transaction_id,
        "desc": description[:100],
        "amount": format_amount(amount),
        "redirect_url": redirect_url,
        "email": email,
    }
    try:
        # No redirects: following one would turn the POST into a GET and drop the payment details.
        resp = requests.post(initiate_url(), json=payload, headers=_headers(), timeout=30, allow_redirects=False)
    except requests.RequestException as exc:
        log.warning("PaySwitch initiate failed for %s: %s", transaction_id, exc)
        raise PaySwitchError("Could not reach PaySwitch. Please try again.") from exc
    body = _json(resp)
    if resp.ok and str(body.get("status", "")).lower() == "success" and body.get("checkout_url"):
        return body["checkout_url"]
    log.warning("PaySwitch refused initiate for %s: HTTP %s %s", transaction_id, resp.status_code, body)
    raise PaySwitchError(_reason(body) or "PaySwitch could not start the payment.")


def status(transaction_id) -> dict:
    """Ask PaySwitch what happened to a transaction. Returns the reply as a dict."""
    if not configured():
        raise PaySwitchError("Online payment is not set up.")
    try:
        resp = requests.get(status_url(transaction_id), headers=_headers(), timeout=30)
    except requests.RequestException as exc:
        raise PaySwitchError("Could not reach PaySwitch.") from exc
    body = _json(resp)
    if resp.status_code >= 500 or (not body and not resp.ok):
        raise PaySwitchError(f"PaySwitch answered HTTP {resp.status_code}.")
    return body


def interpret(data: dict, transaction_id: str) -> dict:
    """Turn a status reply into {state, amount, channel, reason}. Anything unclear stays pending."""
    code = str(data.get("code", "")).strip()
    word = str(data.get("status", "")).strip().lower()
    reported_id = str(data.get("transaction_id") or "").strip()
    result = {
        "state": PENDING,
        "amount": parse_amount(data.get("amount")),
        "channel": str(data.get("r_switch") or data.get("network") or data.get("channel") or "")[:30],
        "reason": _reason(data),
    }
    if reported_id and reported_id != transaction_id:
        result["reason"] = "PaySwitch answered about a different transaction."
        return result
    if code == APPROVED_CODE and word not in FAILED_WORDS:
        result["state"] = SUCCESS
    elif word in FAILED_WORDS:
        result["state"] = FAILED
    return result

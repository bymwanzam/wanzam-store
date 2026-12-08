"""Sending text messages (SMS).

Pick a provider with the SMS_BACKEND setting:

    file      save each text to sent_sms/sms.log instead of sending (default, for development)
    console   print texts to the server console
    letsfish  send through LetsFish / Fish Africa     needs LETSFISH_APP_ID and LETSFISH_APP_SECRET
    arkesel   send through Arkesel (Ghana)            needs ARKESEL_API_KEY
    twilio    send through Twilio (most countries)    needs TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN
    disabled  send nothing
    locmem    keep texts in sms.outbox (used by the tests)

send() never raises: a failed text is logged and False is returned, so a provider
outage can't break checkout or payment.
"""
import logging
import re
import unicodedata
from datetime import datetime

import requests
from django.conf import settings
from django.core.exceptions import ValidationError

log = logging.getLogger(__name__)

outbox = []  # filled by the locmem backend

TIMEOUT = 10  # seconds to wait for the provider


# ---- Phone numbers ---------------------------------------------------------------

def normalize_phone(raw):
    """Turn '024 123 4567', '+233 24 123 4567' or '00233...' into '233241234567'. None if not a phone number."""
    if not raw:
        return None
    raw = raw.strip()
    digits = re.sub(r"\D", "", raw)
    if raw.startswith("+"):
        number = digits
    elif digits.startswith("00"):
        number = digits[2:]
    elif digits.startswith("0"):
        number = settings.SMS_DEFAULT_COUNTRY_CODE + digits[1:]
    else:
        number = digits
    if number.startswith("233") and len(number) != 12:  # Ghana: 233 + 9 digits
        return None
    if not 8 <= len(number) <= 15:
        return None
    return number


def validate_phone(value):
    """Form validator: the number must be one we can text."""
    if value and not normalize_phone(value):
        raise ValidationError("Enter a valid phone number, for example 024 123 4567 or +233 24 123 4567.")


# ---- Message text ---------------------------------------------------------------

_REPLACEMENTS = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...", "×": "x", "₵": "C"}


def plain(text):
    """Keep to plain characters: one accented letter or emoji makes a text cost two to three times more."""
    text = "".join(_REPLACEMENTS.get(ch, ch) for ch in text)
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def shorten(text, length):
    return text if len(text) <= length else text[: length - 3].rstrip() + "..."


# ---- Backends -------------------------------------------------------------------

class SmsError(Exception):
    pass


def _file(number, message):
    path = settings.SMS_FILE_PATH
    path.mkdir(parents=True, exist_ok=True)
    with open(path / "sms.log", "a", encoding="utf-8") as f:
        f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] To: +{number}  ({len(message)} chars)\n{message}\n\n")


def _console(number, message):
    print(f"SMS to +{number}: {message}")


def _locmem(number, message):
    outbox.append({"to": number, "message": message})


def _arkesel(number, message):
    if not settings.ARKESEL_API_KEY:
        raise SmsError("ARKESEL_API_KEY is not set")
    resp = requests.post(
        "https://sms.arkesel.com/api/v2/sms/send",
        headers={"api-key": settings.ARKESEL_API_KEY},
        json={"sender": settings.SMS_SENDER_ID, "message": message, "recipients": [number]},
        timeout=TIMEOUT,
    )
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code != 200 or data.get("status") != "success":
        raise SmsError(f"Arkesel answered {resp.status_code}: {resp.text[:300]}")


LETSFISH_URL = "https://api.letsfish.africa/v1/sms"
# Statuses LetsFish uses for a text it will not deliver (see docs.letsfish.africa)
LETSFISH_REJECTED = {"failed", "no-route-found", "dnc"}


def _letsfish(number, message):
    app_id, secret = settings.LETSFISH_APP_ID, settings.LETSFISH_APP_SECRET
    if not (app_id and secret):
        raise SmsError("LETSFISH_APP_ID / LETSFISH_APP_SECRET are not set")
    resp = requests.post(
        LETSFISH_URL,
        headers={"Authorization": f"Bearer {app_id}.{secret}"},
        json={"sender_id": settings.SMS_SENDER_ID, "message": message, "recipients": [number]},
        timeout=TIMEOUT,
    )
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code not in (200, 201, 202) or data.get("success") is not True:
        raise SmsError(f"LetsFish answered {resp.status_code}: {resp.text[:300]}")
    items = data.get("data") or []
    rejected = [i for i in items if isinstance(i, dict) and i.get("status") in LETSFISH_REJECTED]
    if rejected:
        raise SmsError(f"LetsFish did not accept the text: {rejected}")


def _twilio(number, message):
    sid, token = settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN
    if not (sid and token):
        raise SmsError("TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN are not set")
    resp = requests.post(
        f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
        auth=(sid, token),
        data={"To": f"+{number}", "From": settings.TWILIO_FROM or settings.SMS_SENDER_ID, "Body": message},
        timeout=TIMEOUT,
    )
    if resp.status_code not in (200, 201):
        raise SmsError(f"Twilio answered {resp.status_code}: {resp.text[:300]}")


BACKENDS = {
    "file": _file, "console": _console, "locmem": _locmem,
    "letsfish": _letsfish, "arkesel": _arkesel, "twilio": _twilio,
}


def enabled():
    return settings.SMS_BACKEND in BACKENDS


def send(phone, message):
    """Text one phone number. Returns True if the provider accepted it."""
    backend = BACKENDS.get(settings.SMS_BACKEND)
    if backend is None:  # "disabled" (or a typo, which is logged once per text)
        if settings.SMS_BACKEND != "disabled":
            log.error("Unknown SMS_BACKEND %r; no text sent", settings.SMS_BACKEND)
        return False
    if not (phone or "").strip():
        return False  # nobody to text (e.g. a vendor who hasn't added a phone number)
    number = normalize_phone(phone)
    if not number:
        log.warning("Not texting %r: not a valid phone number", phone)
        return False
    message = plain(message)
    try:
        backend(number, message)
    except Exception:  # noqa: BLE001 - texts must never break the order flow
        log.exception("Could not text +%s", number)
        return False
    log.info("Texted +%s (%d chars)", number, len(message))
    return True

"""Sending SMS.

Two backends, chosen with SMS_BACKEND:
- "console" (default): nothing leaves the server; the message is saved in the log as "recorded only". Safe for testing.
- "http": calls your SMS provider's HTTP API. Provider APIs differ, so the request is described in settings
  (SMS_HTTP_URL, SMS_HTTP_METHOD, SMS_HTTP_PARAMS). Copy the field names from your provider's documentation.

A message that fails is logged as failed and never raises into the caller: a sale or payment must not fail because an
SMS did.
"""
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings
from django.utils import timezone

from .models import SmsLog

logger = logging.getLogger(__name__)
_BD_MOBILE = re.compile(r"^8801[3-9]\d{8}$")
TIMEOUT = 8


class SmsError(Exception):
    pass


def normalize_bd(phone):
    """'01712-345678', '+8801712345678', '8801712345678' -> '8801712345678'. None if it is not a Bangladesh mobile."""
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("00880"):
        digits = digits[2:]
    if digits.startswith("01") and len(digits) == 11:
        digits = "88" + digits
    elif digits.startswith("1") and len(digits) == 10:
        digits = "880" + digits
    return digits if _BD_MOBILE.match(digits) else None


def _http_send(number, message):
    url = settings.SMS_HTTP_URL.strip()
    if not url.startswith(("https://", "http://")):
        raise SmsError("SMS_HTTP_URL is not set.")
    try:
        template = json.loads(settings.SMS_HTTP_PARAMS)
        assert isinstance(template, dict)
    except (ValueError, AssertionError):
        raise SmsError("SMS_HTTP_PARAMS must be a JSON object.")
    values = {"{to}": number, "{message}": message, "{key}": settings.SMS_API_KEY, "{sender}": settings.SMS_SENDER_ID}
    params = {}
    for name, value in template.items():
        value = str(value)
        for placeholder, replacement in values.items():
            value = value.replace(placeholder, replacement)
        params[name] = value
    encoded = urllib.parse.urlencode(params)
    if settings.SMS_HTTP_METHOD.upper() == "GET":
        request = urllib.request.Request(f"{url}{'&' if '?' in url else '?'}{encoded}")
    else:
        request = urllib.request.Request(url, data=encoded.encode(), headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 - URL comes from trusted settings
            body = response.read(2000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise SmsError(f"Gateway returned HTTP {e.code}.")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SmsError(f"Could not reach the gateway ({e.__class__.__name__}).")
    expected = settings.SMS_HTTP_SUCCESS_TEXT
    if expected and expected not in body:
        raise SmsError(f"Gateway replied: {body.strip()[:120]}")
    return body.strip()[:120]


def send_sms(to, message, *, kind=SmsLog.Kind.MANUAL, customer=None, user=None):
    """Send one message and record it. Always returns the SmsLog row; check `.status`."""
    number = normalize_bd(to)
    log = SmsLog.objects.create(to=number or str(to or "")[:20], message=message[:480], kind=kind, customer=customer, created_by=user)
    if number is None:
        log.status, log.detail = SmsLog.Status.FAILED, "Not a valid Bangladesh mobile number."
    elif settings.SMS_BACKEND == "console":
        log.status, log.detail = SmsLog.Status.LOGGED, "SMS_BACKEND is 'console': recorded, not sent."
    elif settings.SMS_BACKEND == "http":
        try:
            log.detail = _http_send(number, message)
            log.status, log.sent_at = SmsLog.Status.SENT, timezone.now()
        except SmsError as e:
            log.status, log.detail = SmsLog.Status.FAILED, str(e)[:250]
            logger.warning("SMS to %s failed: %s", number, e)
    else:
        log.status, log.detail = SmsLog.Status.FAILED, f"Unknown SMS_BACKEND '{settings.SMS_BACKEND}'."
    log.save(update_fields=["status", "detail", "sent_at"])
    return log

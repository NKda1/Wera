"""4 Dec (M16): sending an email, through Resend's REST API.

One function, `send`, that never raises: an email is a courtesy on top of work that has already
happened (a search ran, its jobs are saved), so a failed send is logged and answered False, never
an exception into the scheduler. Nothing is sent while `RESEND_API_KEY` or `EMAIL_FROM` is unset,
or in demo mode — the shared HTTP client refuses every outbound call there (DEMO-02).

The key travels only in the Authorization header and is never logged; the recipient is logged
masked (`j***@example.com`), since a log line is not where an address belongs.

Supabase's auth emails don't come through here: Supabase sends those itself, with Resend as its
custom SMTP (`supabase/templates/README.md`).
"""

import logging
from typing import Any

import httpx

from .. import http
from ..errors import ApiError
from ..settings import get_settings

log = logging.getLogger(__name__)

RESEND_URL = "https://api.resend.com/emails"
TIMEOUT = httpx.Timeout(15.0, connect=5.0)


def mask(address: str) -> str:
    """`jane@example.com` → `j***@example.com`: enough to tell two people apart, not enough to write to."""
    local, at, domain = (address or "").strip().partition("@")
    if not at:
        return "***"
    return f"{local[:1]}***@{domain}"


def configured() -> bool:
    """Whether a send could go out at all: a key and a sender."""
    env = get_settings()
    key = env.resend_api_key.get_secret_value().strip() if env.resend_api_key else ""
    return bool(key and (env.email_from or "").strip())


def send(
    to: str,
    subject: str,
    html: str,
    text: str,
    *,
    idempotency_key: str | None = None,
    email_headers: dict[str, str] | None = None,
) -> bool:
    """Send one email. True when Resend accepted it; False (and a log line) for anything else.

    `idempotency_key` goes to Resend as its `Idempotency-Key` header, so a retried send of the same
    email within Resend's window is answered from the first one rather than delivered twice.
    `email_headers` are headers on the email itself (`List-Unsubscribe`), not on the API request.
    """
    env = get_settings()
    key = env.resend_api_key.get_secret_value().strip() if env.resend_api_key else ""
    sender = (env.email_from or "").strip()
    who = mask(to)
    if not key or not sender:
        log.info("Email to %s not sent: RESEND_API_KEY or EMAIL_FROM isn't set", who)
        return False
    if not to or "@" not in to:
        log.warning("Email not sent: no valid recipient")
        return False
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    body: dict[str, Any] = {"from": sender, "to": [to], "subject": subject, "html": html, "text": text}
    if email_headers:
        body["headers"] = dict(email_headers)
    try:
        response = http.request("POST", RESEND_URL, json=body, headers=headers, timeout=TIMEOUT)
    except ApiError as exc:  # demo mode, or the shared client's own refusal
        log.info("Email to %s not sent: %s", who, exc.message)
        return False
    except httpx.HTTPError as exc:
        log.warning("Email to %s not sent: %s", who, type(exc).__name__)
        return False
    if response.status_code >= 400:
        # Resend's error body names what was wrong ("The from address is not verified"); it holds
        # neither the key nor the recipient.
        try:
            reason = str(response.json().get("message") or response.reason_phrase)
        except ValueError:
            reason = response.reason_phrase
        log.warning("Email to %s refused by Resend (%s): %s", who, response.status_code, reason[:200])
        return False
    log.info("Email to %s sent", who)
    return True

"""15 Dec (M48): the welcome email on a new hosted account's first confirmed sign-in.

`accounts.ensure_account` calls `after_sign_in` when it creates an account's `users` row with a
confirmed address, or when an existing account's address is confirmed for the first time. The send
waits for that transaction to commit (so a request that rolls back welcomes nobody), then runs on a
thread of its own: a sign-in never waits on Resend.

Once per account: the kv key `welcome_sent` is set when Resend accepted the email, and Resend also
gets `Idempotency-Key: welcome-<account>`, so two first requests racing send one email. Nothing is
sent in demo mode (the tests run in it), self-hosted, or without `RESEND_API_KEY` and `EMAIL_FROM`.
An unconfirmed address gets nothing: anyone can type someone else's address at sign-up.
"""

import logging
import threading

from sqlalchemy import event
from sqlalchemy.orm import Session

from ..clock import now_ms
from ..db.session import transaction
from ..email import welcome
from ..settings import get_settings
from ..tenancy import LOCAL
from . import email
from .store import get_kv, set_kv

log = logging.getLogger(__name__)

SENT_KEY = "welcome_sent"


def wanted() -> bool:
    """Whether this install sends welcome emails at all."""
    env = get_settings()
    return env.wera_hosted and not env.wera_demo_mode and email.configured()


def after_sign_in(session: Session, account: str, address: str) -> bool:
    """Queue the welcome for `account` once `session` commits. True when one was queued."""
    if account == LOCAL or not address or "@" not in address or not wanted():
        return False

    def on_commit(_session: Session) -> None:
        start(account, address)

    event.listen(session, "after_commit", on_commit, once=True)
    return True


def start(account: str, address: str) -> None:
    """Send on a daemon thread. A seam: the tests run it inline."""
    threading.Thread(target=send_welcome, args=(account, address), name=f"welcome-{account}", daemon=True).start()


def send_welcome(account: str, address: str) -> bool:
    """Send the welcome unless this account has had it. True when it went now. Never raises."""
    try:
        with transaction(account) as session:
            if get_kv(session, SENT_KEY):
                return False
            subject, html, text = welcome.render(None, get_settings().wera_public_url)
            if not email.send(address, subject, html, text, idempotency_key=f"welcome-{account}"):
                return False
            set_kv(session, SENT_KEY, now_ms())
        log.info("Welcome email sent to %s", email.mask(address))
        return True
    except Exception:  # noqa: BLE001 — a welcome must never break a sign-in
        log.exception("Welcome email to %s failed", email.mask(address))
        return False

"""15 Dec (M46): the beta's funnel, sent server-side to PostHog's capture API.

The web app runs `posthog-js` for page views, but an ad blocker drops those, and the funnel is what the
beta is judged on. So each step is sent from here, where nothing blocks it:

    signup            the account's first `users` row (`accounts.ensure_account`)
    cv_uploaded       a CV saved from an upload or import (`PUT /cv?replace=true`)
    profile_saved     the search profile saved (`PUT /profile`)
    search_started    a search's runs created (`Store._start_runs`)
    search_finished   a run's row finished (`graphs.intake.run_intake`)
    job_shortlisted   a Gate 1 approve (`Store.decide`)
    pack_generated    a pack drafted and waiting for review (`Store.mark_ready`)
    applied           an application marked submitted (`Store.patch_application`)

(`upskill_opened` is the web app's own event: opening a page is all it is.)

**No PII.** `distinct_id` is `account_hash`, the first 16 hex characters of the account id's sha256, the
same id the web app identifies with; never the email. Properties are counts, durations, flags and short
enum-like words (a channel, a status) only: `_clean` drops anything else, so a job title or a CV line
cannot be sent by a later change by mistake.

**Never in the way.** An event is queued when its transaction commits (`capture` with a session) and
sent from one background thread through `http.request` (the netguard'd client), 5 s at most, errors
logged and dropped. No project key (`POSTHOG_PROJECT_KEY`), demo mode, or the local account of a
self-hosted install (nothing to measure), and `capture` does nothing at all.
"""

import hashlib
import re
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import UTC, datetime
from threading import Lock
from typing import Any

import logfire
from sqlalchemy import event
from sqlalchemy.orm import Session

from .settings import get_settings
from .tenancy import LOCAL, PLATFORM, current_user

EVENTS = frozenset(
    {
        "signup",
        "cv_uploaded",
        "profile_saved",
        "search_started",
        "search_finished",
        "job_shortlisted",
        "pack_generated",
        "applied",
    }
)

TIMEOUT_S = 5.0
# A queue this long means PostHog isn't answering; later events are dropped rather than held.
MAX_PENDING = 500
# Strings allowed as property values: a channel, a status, a scope. Never free text.
_WORD = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
PENDING_KEY = "wera_posthog_pending"

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="posthog")
_futures: set[Future[None]] = set()
_lock = Lock()


def account_hash(account: str) -> str:
    """The id PostHog knows an account by: sha256 of the account id, first 16 hex characters. The web
    app computes the same (`lib/analytics.ts`), so its page views and these events are one person."""
    return hashlib.sha256(account.encode()).hexdigest()[:16]


def enabled() -> bool:
    settings = get_settings()
    key = settings.posthog_project_key
    return bool(key and key.get_secret_value().strip()) and not settings.wera_demo_mode


def _clean(properties: dict[str, Any] | None) -> dict[str, Any]:
    """Numbers, flags and short lowercase words; everything else is dropped."""
    out: dict[str, Any] = {}
    for name, value in (properties or {}).items():
        if not _WORD.match(name):
            continue
        number = isinstance(value, int | float) and value == value  # bools are ints; NaN is not equal to itself
        word = isinstance(value, str) and _WORD.match(value) is not None
        if number or word:
            out[name] = value
    return out


def _payload(name: str, account: str, properties: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "event": name,
        "distinct_id": account_hash(account),
        "properties": {**_clean(properties), "$lib": "wera-agent", "environment": get_settings().environment},
        "timestamp": datetime.now(UTC).isoformat(),
    }


def _send(batch: list[dict[str, Any]]) -> None:
    from . import http

    settings = get_settings()
    key = settings.posthog_project_key
    if not batch or key is None:
        return
    url = f"{settings.posthog_host.rstrip('/')}/batch/"
    try:
        response = http.request("POST", url, json={"api_key": key.get_secret_value(), "batch": batch}, timeout=TIMEOUT_S)
        if response.status_code >= 400:
            logfire.warn("PostHog refused {count} event(s): {status}", count=len(batch), status=response.status_code)
    except Exception as exc:  # never the caller's problem
        logfire.warn("PostHog events not sent: {error}", count=len(batch), error=type(exc).__name__)


def _submit(batch: list[dict[str, Any]]) -> None:
    with _lock:
        if len(_futures) >= MAX_PENDING:
            logfire.warn("PostHog queue full; {count} event(s) dropped", count=len(batch))
            return
        future = _executor.submit(_send, batch)
        _futures.add(future)
    future.add_done_callback(lambda done: _discard(done))


def _discard(future: Future[None]) -> None:
    with _lock:
        _futures.discard(future)


def capture(
    name: str, properties: dict[str, Any] | None = None, *, account: str | None = None, session: Session | None = None
) -> None:
    """Send one funnel event for `account` (the one in context by default). With `session`, it waits for
    that session's commit and is dropped on a rollback, so a step that failed is never counted."""
    if name not in EVENTS or not enabled():
        return
    who = account or current_user()
    if who in (LOCAL, PLATFORM):
        return
    payload = _payload(name, who, properties)
    if session is None:
        _submit([payload])
    else:
        session.info.setdefault(PENDING_KEY, []).append(payload)


def flush(timeout: float = TIMEOUT_S) -> None:
    """Wait for what has been handed to the sender (tests, and a process about to exit)."""
    with _lock:
        pending = list(_futures)
    if pending:
        wait(pending, timeout=timeout)


@event.listens_for(Session, "after_commit")
def _after_commit(session: Session) -> None:
    pending = session.info.pop(PENDING_KEY, None)
    if pending:
        _submit(pending)


@event.listens_for(Session, "after_rollback")
def _after_rollback(session: Session) -> None:
    session.info.pop(PENDING_KEY, None)

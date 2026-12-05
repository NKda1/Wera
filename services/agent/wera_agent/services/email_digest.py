"""4 Dec (M16): the new-jobs email, after a scheduled search — whether to send it, and which jobs.

Called by the scheduler once a scheduled search has finished (`after_scheduled_search`). It sends
only when every one of these holds, and answers False otherwise, without raising:

* the account turned the email on (`settings.emailDigest`, off by default);
* the account has a sign-in email (`users.email`);
* the run found new jobs at the Jobs screen's "good" band or above (`cv_strength.STRONG_AT`, 6.5),
  not rough-only — the same rule as a "strong match" on the CV strength card. A job is the run's
  when its `foundBy` names the run, or, for one saved without it, when it was first seen while the
  run was going;
* this run hasn't had its email already (kv `digest_sent:<run id>`), so a retried hook or a second
  scheduler process sends once. Resend also gets `Idempotency-Key: digest-<run id>`.

The kv key is set only when Resend accepted the email: a send that failed (no key yet, Resend down)
can go out when the hook is called again for the same run.
"""

import hashlib
import logging
import re

from sqlalchemy.orm import Session

from ..clock import parse_ms
from ..db import state
from ..db.models import IntakeRunRow, UserRow
from ..db.session import account_of
from ..email import digest, links
from ..errors import ApiError
from ..schemas.cv_strength import CvStrength
from ..schemas.jobs import Job, ScoredJob
from ..settings import get_settings
from ..tenancy import acting_for
from . import cv_strength
from .email import mask, send
from .store import Store, get_kv, set_kv

log = logging.getLogger(__name__)

SENT_KEY = "digest_sent:"
FIT_AT = cv_strength.STRONG_AT
KV_KEY_MAX = 64  # `kv.key` is String(64)


def sent_key(run_id: str) -> str:
    key = f"{SENT_KEY}{run_id}"
    if len(key) <= KV_KEY_MAX:
        return key
    return f"{SENT_KEY}{hashlib.sha256(run_id.encode()).hexdigest()[:40]}"


def place_label(job: Job) -> str:
    """Where a job is, short — `formatLocation` in apps/web/lib/format.ts, without the country table.

    "London, hybrid"; "Remote · 35 countries" for a feed's "Remote (Albania, Andorra, …)".
    """
    mode = job.remote if job.remote and job.remote != "onsite" else None
    raw = job.location.raw or ""
    if not job.location.city:
        wrapped = re.match(r"^\s*remote\s*\((.*)\)\s*$", raw, re.I | re.S)
        inner = wrapped.group(1) if wrapped else raw
        places = [p.strip() for p in inner.split(",") if p.strip()]
        if wrapped or len(places) > 6:
            where = ", ".join(places) if len(places) <= 3 else f"{len(places)} places"
            label = "Remote" if wrapped else (mode.capitalize() if mode else "")
            if not where:
                return label or raw
            return f"{label} · {where}" if label else where
    place = job.location.city or raw
    return f"{place}, {mode}" if mode and place else (place or (mode or "").capitalize())


def _the_runs(job: ScoredJob, run_id: str, window: tuple[int, int] | None) -> bool:
    if job.found_by is not None:
        return job.found_by.run_id == run_id
    if window is None:
        return False
    try:
        seen = parse_ms(job.first_seen)
    except (TypeError, ValueError):
        return False
    return window[0] <= seen <= window[1]


def _window(session: Session, run_id: str, now: int) -> tuple[int, int] | None:
    run = session.get(IntakeRunRow, run_id)
    if run is None or run.user_id != account_of(session):
        return None
    start = parse_ms(run.started_at)
    end = parse_ms(run.finished_at) if run.finished_at else now
    return start, max(start, end)


def best_new_jobs(session: Session, run_id: str, now: int) -> list[ScoredJob]:
    """The run's new jobs at the bar, best first: the Jobs screen's list (`Store.list_jobs`), so the
    totals and what's left out (possibly closed) are the screen's own."""
    window = _window(session, run_id, now)
    listed = Store(session, now).list_jobs(status="new", min_score=FIT_AT)
    mine = [j for j in listed if not j.fit.rough_only and _the_runs(j, run_id, window)]
    return sorted(mine, key=lambda j: j.fit.total, reverse=True)


def _first_name(store: Store) -> str | None:
    try:
        name = store.cv().person.name.strip()
    except ApiError:
        return None
    return name.split()[0] if name else None


def _strength(store: Store, now: int) -> CvStrength | None:
    try:
        return cv_strength.build(store.s, store.cv(), store.get_profile(), now)
    except Exception:  # noqa: BLE001 — the email goes without the score rather than not at all
        log.info("Digest: CV strength not available for this account")
        return None


def after_scheduled_search(session: Session, account_id: str, run_id: str, now: int) -> bool:
    """Send the new-jobs email for one finished scheduled search. True when it was sent now.

    `session` must be the account's own (`transaction(account_id)`); the caller commits it, which is
    what keeps the sent mark. Never raises.
    """
    if account_of(session) != account_id:
        log.warning("Digest not sent: the session belongs to another account")
        return False
    try:
        with acting_for(account_id):
            return _send_for(session, account_id, run_id, now)
    except Exception:  # noqa: BLE001 — a digest must never break the scheduled run that called it
        log.exception("Digest for run %s failed", run_id)
        return False


def _send_for(session: Session, account_id: str, run_id: str, now: int) -> bool:
    try:
        settings = state.settings_data(session)
    except ApiError:
        return False
    if not settings.get("emailDigest"):
        return False
    user = session.get(UserRow, account_id)
    to = (user.email or "").strip() if user is not None else ""
    if not to:
        log.info("Digest for run %s not sent: the account has no email", run_id)
        return False
    key = sent_key(run_id)
    if get_kv(session, key):
        return False
    jobs = best_new_jobs(session, run_id, now)
    if not jobs:
        log.info("Digest for run %s not sent: no new jobs at %s or above", run_id, FIT_AT)
        return False
    store = Store(session, now)
    picked = [
        digest.DigestJob(title=j.title, company=j.company, place=place_label(j), fit=round(j.fit.total, 1))
        for j in jobs[: digest.TOP]
    ]
    base = get_settings().wera_public_url
    off = links.off_urls(base, account_id)
    subject, html, text = digest.render(
        _first_name(store), picked, _strength(store, now), base, total_new=len(jobs), off_url=off[0] if off else None
    )
    # RFC 8058 one-click: the inbox's own Unsubscribe button POSTs to the second address (5 Dec).
    headers = {"List-Unsubscribe": f"<{off[1]}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"} if off else None
    if not send(to, subject, html, text, idempotency_key=f"digest-{run_id}", email_headers=headers):
        return False
    set_kv(session, key, now)
    session.flush()
    log.info("Digest for run %s sent to %s (%d jobs)", run_id, mask(to), len(jobs))
    return True

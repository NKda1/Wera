"""15 Dec (M44): what the scheduled jobs did, and saying so when they didn't.

Before this, every job caught its own exceptions and logged them, and APScheduler's own log lines
below WARNING are filtered out (`observability`): a backup that failed every night for a week, or an
inbox job that raised `NO_CHANNELS` for an account, left nothing anyone would see. Now:

* **One wrapper, `tracked`, around every scheduled job.** It runs the job only on the leader
  (`services.leader`), records a `job_runs` row (ok, failed or skipped, with the error and what the run
  counted), refreshes the heartbeat, and never raises into the scheduler. A per-account pass (the daily
  intake, a scheduled search) adds one row per account it ran for (`record`).
* **An alert to the admins** (`alert`) when a job fails or misses its slot by more than two hours (the
  watchdog, `missed_slot`): one email per job per six hours, through Resend (`services.email`). The
  admins are `ADMIN_EMAILS` and every account whose `role` is admin.
* **The heartbeat**: a Redis key with the time of the leader's last tick or job, read by `/healthz?deep=1`.

Nothing here raises: a record that can't be written, or an alert that can't be sent, is logged, and the
job's own work stands.
"""

import asyncio
import contextvars
import json
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import logfire

from ..clock import iso, now_ms, parse_ms

OK, FAILED, SKIPPED, MISSED = "ok", "failed", "skipped", "missed"
STATUSES = (OK, FAILED, SKIPPED, MISSED)

# An alert per job at most this often, however often it fails.
ALERT_EVERY_SECONDS = 6 * 60 * 60
# A slot this late with no run is a missed slot.
MISSED_AFTER = timedelta(hours=2)
# The catch-up runs at start-up for a daily job whose last ok run is older than this.
CATCH_UP_AFTER = timedelta(days=1)

HEARTBEAT_KEY = "wera:scheduler:heartbeat"
ALERT_KEY = "wera:scheduler:alerted:{job}"
ERROR_CHARS = 2000

# Alerts already sent, when there is no Redis to remember them: the job → when (epoch seconds).
_alerted: dict[str, float] = {}
# The heartbeat without Redis, for `/healthz?deep=1` in the same process.
_heartbeat: dict[str, Any] = {}


@dataclass
class Run:
    """The job run in progress, for the job's own body to add to (`current()`)."""

    job: str
    account: str | None = None
    status: str = OK
    error: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def skip(self, reason: str) -> None:
        """Nothing for this run to do, and why: recorded as skipped, not ok."""
        self.status = SKIPPED
        self.detail["reason"] = reason

    def count(self, key: str, by: int = 1) -> None:
        self.detail[key] = int(self.detail.get(key, 0)) + by

    def fail(self, error: str) -> None:
        self.status = FAILED
        self.error = error[:ERROR_CHARS]


_current: contextvars.ContextVar[Run | None] = contextvars.ContextVar("job_run", default=None)


def current() -> Run | None:
    """The run the scheduler is in, or None outside a tracked job (a click, a test)."""
    return _current.get()


def _redis() -> Any | None:
    """Redis when it answers, else None. Never raises (demo mode, no Redis, tests)."""
    try:
        from ..sources import targets

        return targets.connect()
    except Exception:  # noqa: BLE001 — no Redis means the in-process fallbacks
        return None


def describe_error(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    return text[:ERROR_CHARS]


def record(
    job: str,
    *,
    status: str,
    account: str | None = None,
    started_at: str | None = None,
    finished_at: str | None = None,
    error: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """One `job_runs` row. Never raises: a row that can't be written costs the record, not the job."""
    from ..db.models import JobRunRow
    from ..db.session import transaction
    from ..tenancy import LOCAL

    at = iso(now_ms())
    try:
        with transaction(LOCAL) as session:
            session.add(
                JobRunRow(
                    job=job[:120],
                    account=account,
                    started_at=started_at or at,
                    finished_at=finished_at or at,
                    status=status,
                    error=(error or None) and error[:ERROR_CHARS],
                    detail=dict(detail or {}),
                )
            )
    except Exception:  # noqa: BLE001 — logged, never raised into the scheduler
        logfire.exception("Couldn't record the {job} run", job=job)


def last_run(job: str, *, statuses: tuple[str, ...] = (OK,)) -> str | None:
    """When the job last started a platform-level run with one of `statuses`, or None."""
    from sqlalchemy import func, select

    from ..db.models import JobRunRow
    from ..db.session import transaction
    from ..tenancy import LOCAL

    with transaction(LOCAL) as session:
        return session.scalar(
            select(func.max(JobRunRow.started_at)).where(
                JobRunRow.job == job, JobRunRow.status.in_(statuses), JobRunRow.account.is_(None)
            )
        )


def ever_ran(job: str) -> bool:
    """Whether the job has any row at all (a failed or missed one included)."""
    from sqlalchemy import select

    from ..db.models import JobRunRow
    from ..db.session import transaction
    from ..tenancy import LOCAL

    with transaction(LOCAL) as session:
        return session.scalar(select(JobRunRow.id).where(JobRunRow.job == job).limit(1)) is not None


def catch_up_due(job: str) -> bool:
    """A daily job to run again at start-up: its last ok run is more than a day old, or it has failed or
    been missed and never succeeded. A job with no rows at all is new here, and its first slot is soon
    enough. Never raises: a table that can't be read means no catch-up, not a failed start."""
    try:
        last = last_run(job)
        if last is None:
            return ever_ran(job)
        return now_ms() - parse_ms(last) > CATCH_UP_AFTER.total_seconds() * 1000
    except Exception:  # noqa: BLE001
        logfire.exception("Couldn't read the {job} runs for a catch-up", job=job)
        return False


# ---- the heartbeat -------------------------------------------------------------------------------


def beat(*, leader: bool = True) -> None:
    """The scheduler is alive (and, with `leader`, running jobs). Never raises."""
    value = {"at": iso(now_ms()), "pid": os.getpid(), "leader": leader}
    _heartbeat.clear()
    _heartbeat.update(value)
    redis = _redis()
    if redis is None:
        return
    try:
        redis.set(HEARTBEAT_KEY, json.dumps(value), ex=24 * 60 * 60)
    except Exception:  # noqa: BLE001
        logfire.warn("Couldn't write the scheduler heartbeat")


def heartbeat(redis: Any | None = None) -> dict[str, Any] | None:
    """The last heartbeat, with its age in seconds, or None when there has been none."""
    value: dict[str, Any] | None = None
    if redis is not None:
        try:
            raw = redis.get(HEARTBEAT_KEY)
            value = json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001
            value = None
    if value is None and _heartbeat:
        value = dict(_heartbeat)
    if not value or not value.get("at"):
        return None
    return {**value, "ageSeconds": round((now_ms() - parse_ms(str(value["at"]))) / 1000, 1)}


# ---- alerts --------------------------------------------------------------------------------------


def admin_recipients() -> list[str]:
    """`ADMIN_EMAILS` and every admin account's address, lowercased and once each."""
    from sqlalchemy import or_, select

    from ..db.models import UserRow
    from ..db.session import transaction
    from ..tenancy import LOCAL
    from .accounts import admin_emails

    found = set(admin_emails())
    try:
        with transaction(LOCAL) as session:
            admin = or_(UserRow.is_admin.is_(True), UserRow.role == "admin")
            rows = session.scalars(select(UserRow.email).where(admin).execution_options(all_accounts=True))
            found |= {email.strip().lower() for email in rows if email and "@" in email}
    except Exception:  # noqa: BLE001 — the env's list still gets the alert
        logfire.exception("Couldn't read the admin accounts for an alert")
    return sorted(found)


def _first_alert(job: str) -> bool:
    """Whether no alert for this job has gone in the last six hours, marking that one has."""
    redis = _redis()
    if redis is not None:
        try:
            return bool(redis.set(ALERT_KEY.format(job=job), iso(now_ms()), nx=True, ex=ALERT_EVERY_SECONDS))
        except Exception:  # noqa: BLE001 — fall back to this process's memory
            pass
    now = now_ms() / 1000
    last = _alerted.get(job)
    if last is not None and now - last < ALERT_EVERY_SECONDS:
        return False
    _alerted[job] = now
    return True


def alert(job: str, problem: str, *, error: str | None = None) -> bool:
    """Email the admins that `job` failed or missed its slot. At most once per job per six hours;
    True when it went to someone. Never raises."""
    from . import email

    try:
        if not _first_alert(job):
            return False
        recipients = admin_recipients()
        if not recipients:
            logfire.warn("No admin to tell that {job} {problem}: set ADMIN_EMAILS", job=job, problem=problem)
            return False
        subject = f"WERA: scheduled job {job} {problem}"
        lines = [
            f"The scheduled job {job} {problem} at {iso(now_ms())}.",
            f"Error: {error}" if error else "",
            'The job_runs table has the details. Runbook: docs/wiki/Runbooks.md, "Scheduled jobs didn\'t run".',
            "You won't get another alert for this job for six hours.",
        ]
        text = "\n\n".join(line for line in lines if line)
        html = "".join(f"<p>{_escape(line)}</p>" for line in lines if line)
        sent = [to for to in recipients if email.send(to, subject, html, text)]
        logfire.warn("Alerted {count} admin(s): {job} {problem}", count=len(sent), job=job, problem=problem)
        return bool(sent)
    except Exception:  # noqa: BLE001
        logfire.exception("Couldn't send the alert for {job}", job=job)
        return False


def _escape(text: str) -> str:
    import html

    return html.escape(text)


# ---- the wrapper ---------------------------------------------------------------------------------


async def tracked(job: str, body: Callable[..., Awaitable[Any]], *args: Any, account: str | None = None) -> None:
    """Run one scheduled job: on the leader only, recorded, its failure alerted, never raised."""
    from . import leader

    if not leader.is_leader():
        logfire.debug("{job} left to the scheduler holding the lock", job=job)
        return
    run = Run(job=job, account=account)
    token = _current.set(run)
    started = iso(now_ms())
    try:
        await body(*args)
    except Exception as exc:  # noqa: BLE001 — recorded and alerted, never raised into the scheduler
        logfire.exception("Scheduled job {job} failed", job=job)
        run.fail(describe_error(exc))
    finally:
        _current.reset(token)
    await asyncio.to_thread(
        record,
        job,
        status=run.status,
        account=run.account,
        started_at=started,
        error=run.error,
        detail=run.detail,
    )
    beat()
    if run.status == FAILED:
        await asyncio.to_thread(alert, job, "failed", error=run.error)


# ---- missed slots --------------------------------------------------------------------------------


def last_slot(trigger: Any, now: datetime, *, since: datetime) -> datetime | None:
    """The trigger's latest fire time in `(since, now - MISSED_AFTER]`, or None."""
    cutoff = now - MISSED_AFTER
    if cutoff <= since:
        return None
    at = trigger.get_next_fire_time(None, since + timedelta(seconds=1))
    found: datetime | None = None
    for _ in range(10_000):  # a cron every minute for a week; far more than any job here
        if at is None or at > cutoff:
            break
        found = at
        at = trigger.get_next_fire_time(at, at + timedelta(seconds=1))
    return found


def missed_slot(job: str, trigger: Any, now: datetime, *, since: datetime) -> datetime | None:
    """The slot `job` missed by more than two hours, or None: its last slot after `since` (when this
    scheduler started watching it) with no run of any kind at or after it. A failed run is not a
    missed one — it has had its own alert."""
    slot = last_slot(trigger, now, since=since)
    if slot is None:
        return None
    try:
        last = last_run(job, statuses=(OK, FAILED, SKIPPED))
    except Exception:  # noqa: BLE001 — a table that can't be read is no evidence of a missed slot
        logfire.exception("Couldn't read the {job} runs for the watchdog", job=job)
        return None
    slot_ms = int(slot.astimezone(UTC).timestamp() * 1000)
    # A minute's slack: a run records when it started, which can be a few seconds before the slot
    # on a clock that disagrees with the trigger's.
    if last is not None and parse_ms(last) >= slot_ms - 60_000:
        return None
    return slot


# ---- /healthz?deep=1 -----------------------------------------------------------------------------

# A heartbeat older than this means no scheduler holds the lock: three missed renewals.
HEARTBEAT_STALE_SECONDS = 90


def _pings(redis: Any | None) -> bool:
    try:
        return redis is not None and bool(redis.ping())
    except Exception:  # noqa: BLE001
        return False


def deep_health() -> tuple[bool, dict[str, Any]]:
    """15 Dec (M44): the database, Redis and the scheduler's heartbeat, for `/healthz?deep=1`. Answers
    only true/false and ages — nothing an unauthenticated caller shouldn't see. Demo mode checks the
    database alone, since it runs no Redis and no schedule."""
    from sqlalchemy import text

    from ..db.session import transaction
    from ..settings import get_settings
    from ..tenancy import LOCAL

    checks: dict[str, Any] = {}
    try:
        with transaction(LOCAL) as session:
            session.execute(text("select 1"))
        checks["db"] = {"ok": True}
    except Exception as exc:  # noqa: BLE001
        checks["db"] = {"ok": False, "error": type(exc).__name__}
    if get_settings().wera_demo_mode:
        checks["redis"] = checks["scheduler"] = {"ok": True, "skipped": "demo mode"}
    else:
        redis = _redis()
        # 15 Dec (M45): a ping of its own, not the client's last one (`/readyz`).
        checks["redis"] = {"ok": _pings(redis)}
        beat_ = heartbeat(redis)
        if beat_ is None:
            checks["scheduler"] = {"ok": False, "heartbeat": None}
        else:
            age = float(beat_["ageSeconds"])
            checks["scheduler"] = {"ok": age <= HEARTBEAT_STALE_SECONDS, "heartbeatAgeSeconds": age}
    return all(bool(check.get("ok")) for check in checks.values()), checks

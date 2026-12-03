"""When intake runs on its own (SCH-01).

The watchlist once a day, early, so a shortlist is waiting in the morning. The inbox every three
hours through the day, because an alert email arrives when it arrives and a graduate vacancy can
close in a week.

**Board search runs on its own only when the person has said so.** It is the channel that spends
Firecrawl credits, and a bill is a decision, not a background task — so it is off until they turn
on the scheduled search in Settings and choose when (`settings.searchSchedule`). Then each run is
the whole search pipeline (SRCH-20): the Strategist's plan, refreshed if the CV or profile changed
since it was made; its searches through Serper; the Harvester reading what they found; and 8–12
jobs scored. What bounds it is the weekly Firecrawl ceiling (`max_credits_per_week`) and the
Serper cap per run, which a schedule needs and a click didn't.

Changing the schedule in Settings applies at once (`apply_search_schedule`), with no restart.

Two settings do the real work:

* `coalesce` — a laptop that was asleep at 06:30 runs the morning job **once** when it wakes,
  not once for every slot it missed.
* `misfire_grace_time` — a run that starts late still counts, instead of being skipped for being
  a few minutes behind.

Off in demo mode: a demo that quietly made network calls in the background would be a lie
(DEMO-02).
"""

from typing import Any

import logfire
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from ..settings import get_settings

# SCH-01. Local time, because "06:30" means the person's morning.
WATCHLIST_HOUR, WATCHLIST_MINUTE = 6, 30
INBOX_HOURS = "7-22/3"

# SRCH-13: the lifecycle sweep, after the watchlist rather than before it — the watchlist's fresh
# feed answers confirm a chunk of the estate for free, which is that many fewer HTTP checks.
# 07:20, not 07:00: the inbox check runs at 07:00 too, and the two were scheduled on the same minute.
RECHECK_HOUR, RECHECK_MINUTE = 7, 20

# REL-05: the nightly database backup, before the morning's jobs start writing.
BACKUP_HOUR, BACKUP_MINUTE = 3, 0

# OBS-01: the Logfire archive, after the backup rather than during it, so a dump is never taken
# halfway through a night's worth of records.
ARCHIVE_HOUR, ARCHIVE_MINUTE = 3, 15
ARCHIVE_JOB = "telemetry-archive"
CATCH_UP_JOB = "telemetry-catch-up"
# Long enough for the app to finish starting; the catch-up is a background read, not a gate.
CATCH_UP_DELAY_SECONDS = 60

# A missed run is still worth doing when the machine comes back.
GRACE_SECONDS = 60 * 60

# Phase 6: the day's provider meters, written to `provider_calls_daily` just after midnight UTC.
ROLLUP_HOUR, ROLLUP_MINUTE = 0, 5
ROLLUP_JOB = "provider-rollup"

_scheduler: AsyncIOScheduler | None = None


async def _run_channels(channels: list[str], *, key: str = "scheduledIntake", account: str | None = None) -> None:
    """One scheduled pass, for each account that switched it on (M2). Failures are swallowed
    deliberately: a scheduled run that raises would kill the job, and the next morning would be silent.
    """
    import asyncio

    from ..db.session import transaction
    from ..graphs import intake
    from ..services.accounts import account_ids, scheduled_for
    from ..services.store import Store
    from ..sources.provider_guard import scheduled_run
    from ..tenancy import acting_for

    for one in [account] if account else account_ids():
        if not scheduled_for(one, key):
            continue
        with acting_for(one):
            try:
                with transaction() as session:
                    store = Store(session)
                    ids = store.start_runs(channels, scheduled=True)
                # 31 Nov: a scheduled run's guards keep the share the interactive searches leave back for it.
                with scheduled_run():
                    await asyncio.to_thread(intake.run, channels, ids)
            except Exception:  # noqa: BLE001 — logged, never raised into the scheduler
                logfire.exception("Scheduled intake for {channels} failed for an account", channels=channels)


# SCH-05: the jobs `scheduledIntake` turns on — off by default, every one of them.
INTAKE_JOBS = ("morning-watchlist", "inbox-check", "daily-recheck")


def build(*, intake: bool = False) -> AsyncIOScheduler:
    """The schedule, configured but not running.

    Separate from `start` because starting an asyncio scheduler needs a running event loop,
    which the app's lifespan has and a test asserting on cron fields shouldn't need. Backups and
    the telemetry archive are always on; the daily intake jobs only with `intake` (SCH-05).
    """
    scheduler = AsyncIOScheduler(job_defaults={"coalesce": True, "misfire_grace_time": GRACE_SECONDS, "max_instances": 1})
    if intake:
        _add_intake_jobs(scheduler)
    scheduler.add_job(
        _backup,
        CronTrigger(hour=BACKUP_HOUR, minute=BACKUP_MINUTE),
        id="nightly-backup",
        replace_existing=True,
    )
    scheduler.add_job(
        _archive,
        CronTrigger(hour=ARCHIVE_HOUR, minute=ARCHIVE_MINUTE),
        id=ARCHIVE_JOB,
        replace_existing=True,
    )
    # Phase 6 (31 Nov): the provider meters are UTC days, so the snapshot is at 00:05 UTC, a few minutes past
    # the day's end, when the day's counts are settled.
    scheduler.add_job(
        _snapshot_provider_day,
        CronTrigger(hour=ROLLUP_HOUR, minute=ROLLUP_MINUTE, timezone="UTC"),
        id=ROLLUP_JOB,
        replace_existing=True,
    )
    return scheduler


def _add_intake_jobs(scheduler: AsyncIOScheduler) -> None:
    scheduler.add_job(
        _run_channels,
        CronTrigger(hour=WATCHLIST_HOUR, minute=WATCHLIST_MINUTE),
        # The watchlist alone. `board_search` is deliberately absent — see the module docstring.
        args=[["watchlist"]],
        id="morning-watchlist",
        replace_existing=True,
    )
    scheduler.add_job(
        _run_channels,
        CronTrigger(hour=INBOX_HOURS, minute=0),
        args=[["email_alert"]],
        id="inbox-check",
        replace_existing=True,
    )
    scheduler.add_job(
        _recheck,
        CronTrigger(hour=RECHECK_HOUR, minute=RECHECK_MINUTE),
        id="daily-recheck",
        replace_existing=True,
    )


def apply_intake_schedule(enabled: bool) -> None:
    """Add or remove the daily intake jobs to match the person's setting (SCH-05). At once."""
    if _scheduler is None:
        return
    for job_id in INTAKE_JOBS:
        if _scheduler.get_job(job_id) is not None:
            _scheduler.remove_job(job_id)
    if enabled:
        _add_intake_jobs(_scheduler)
    logfire.info("Daily intake (watchlist, inbox, open-job sweep) is {state}", state="on" if enabled else "off")


def stored_intake_enabled() -> bool:
    """The person's `scheduledIntake`: false when it has never been set, and false when it can't be
    read — a run nobody can be sure was wanted is not one to start."""
    from ..db import state
    from ..db.session import transaction

    try:
        with transaction() as session:
            return bool(state.settings_data(session).get("scheduledIntake", False))
    except Exception:  # noqa: BLE001
        logfire.exception("Couldn't read the daily intake setting")
        return False


SEARCH_JOB = "scheduled-search"


def search_job_id(account: str | None = None) -> str:
    """Each account's scheduled search is its own job, at its own cron time (M2, 30 Nov)."""
    from ..tenancy import current_user

    return f"{SEARCH_JOB}:{account or current_user()}"


async def _scheduled_search(account: str | None = None) -> None:
    """The person's scheduled job search: one pass of the search pipeline (SRCH-20).

    Nothing to do here but start it. Stage 1 of the pipeline refreshes the Strategist's plan when
    the CV or profile has changed, so a schedule that runs every weekday pays for a plan once, not
    five times — and a plan that can't be made (budget, provider) doesn't stop the search: the
    queries are built from the CV and profile alone.
    """
    with logfire.span("scheduled search"):
        await _run_channels(["board_search"], key="searchSchedule", account=account)


def apply_search_schedule(schedule: dict[str, Any], *, account: str | None = None) -> None:
    """Add, move or remove one account's scheduled search to match its setting. Applies at once; a
    no-op in demo mode, where nothing is scheduled at all. `account` defaults to the one in context."""
    from ..tenancy import current_user

    if _scheduler is None:
        return
    account = account or current_user()
    job_id = search_job_id(account)
    if _scheduler.get_job(job_id) is not None:
        _scheduler.remove_job(job_id)
    if not schedule.get("enabled"):
        logfire.info("Scheduled search is off")
        return
    cron = str(schedule.get("cron") or "")
    try:
        trigger = CronTrigger.from_crontab(cron)
    except ValueError:
        logfire.warn("Scheduled search not set: {cron!r} isn't a schedule", cron=cron)
        return
    job = _scheduler.add_job(_scheduled_search, trigger, args=[account], id=job_id, replace_existing=True)
    logfire.info("Scheduled search set: {cron}, next at {next}", cron=cron, next=str(getattr(job, "next_run_time", None)))


def next_search_at(schedule: dict[str, Any]) -> str | None:
    """When the scheduled search next runs, for the Settings screen. Computed from the setting
    itself, so it is right whether or not this process's scheduler is the one running it."""
    from datetime import datetime

    if not schedule.get("enabled"):
        return None
    try:
        trigger = CronTrigger.from_crontab(str(schedule.get("cron") or ""))
    except ValueError:
        return None
    now = datetime.now().astimezone()
    at = trigger.get_next_fire_time(None, now)
    return at.isoformat() if at else None


async def _recheck() -> None:
    """SRCH-13: ask whether the jobs WERA already found still exist. Free, and its own job
    rather than a channel — it fetches nothing new, so it has no `intake_runs` row to write."""
    from ..graphs import recheck
    from ..services.accounts import account_ids, scheduled_for
    from ..tenancy import acting_for

    for account in account_ids():
        if not scheduled_for(account, "scheduledIntake"):
            continue
        with acting_for(account):
            try:
                await recheck.run_async()
            except Exception:  # noqa: BLE001 — logged, never raised into the scheduler
                logfire.exception("Lifecycle sweep failed for an account")


async def _backup() -> None:
    """REL-05: tonight's `pg_dump`. Off the event loop, since a dump can take a while."""
    import asyncio

    from ..db.backup import backup

    try:
        await asyncio.to_thread(backup)
    except Exception:  # noqa: BLE001 — logged, never raised into the scheduler
        logfire.exception("Nightly database backup failed")


async def _snapshot_provider_day() -> None:
    """Phase 6: yesterday's Redis meters, written as the day's totals. Without Redis there is nothing to read,
    and the account rows written at each call already hold the day."""
    import asyncio

    from ..services import provider_rollups
    from ..sources import targets

    try:
        redis = await asyncio.to_thread(targets.connect)
        await asyncio.to_thread(provider_rollups.snapshot, redis, provider_rollups.yesterday_utc())
    except Exception:  # noqa: BLE001 — logged, never raised into the scheduler
        logfire.exception("Provider rollup snapshot failed")


async def _archive() -> None:
    """OBS-01: copy Logfire's new records into `telemetry.records`. Without a read token there is
    nothing to do, and that is said once rather than raised."""
    import asyncio

    from ..services import telemetry_archive

    reason = telemetry_archive.refusal()
    if reason:
        logfire.info("Telemetry archive skipped: {reason}", reason=reason)
        return
    try:
        await asyncio.to_thread(telemetry_archive.archive)
    except Exception:  # noqa: BLE001 — logged, never raised into the scheduler
        logfire.exception("Telemetry archive failed")


def _archive_due() -> bool:
    """A laptop asleep at 03:15 for a week still archives that week: on the next start, if the
    last archive is more than a day old. Logfire keeps thirty days, so a missed night is only
    lost if the machine stays off for a month."""
    from ..services import telemetry_archive

    try:
        return telemetry_archive.due()
    except Exception:  # noqa: BLE001 — a schedule that can't read its state still starts
        logfire.exception("Couldn't read the telemetry archive's state")
        return False


def start() -> AsyncIOScheduler | None:
    """Starts the schedule, or doesn't, in demo mode. Idempotent."""
    global _scheduler
    if get_settings().wera_demo_mode:
        logfire.info("Demo mode: intake is not scheduled")
        return None
    if _scheduler is not None:
        return _scheduler
    intake = stored_intake_enabled()
    scheduler = build(intake=intake)
    scheduler.start()
    _scheduler = scheduler
    logfire.info(
        "Scheduled: backup at {backup}:00, telemetry archive at {archive}:{archive_minute:02d}; daily intake {intake}"
        " (watchlist {hour}:{minute:02d}, inbox {inbox}, open-job sweep {recheck}:00).",
        intake="on" if intake else "off (turn it on in Settings)",
        hour=WATCHLIST_HOUR,
        minute=WATCHLIST_MINUTE,
        inbox=INBOX_HOURS,
        recheck=RECHECK_HOUR,
        backup=BACKUP_HOUR,
        archive=ARCHIVE_HOUR,
        archive_minute=ARCHIVE_MINUTE,
    )
    # One scheduled search per account, each at its own time (M2, 30 Nov).
    from ..services.accounts import account_ids

    try:
        accounts = account_ids()
    except Exception:  # noqa: BLE001 — no database yet means no accounts to schedule, not a failed start
        logfire.warn("Scheduled searches not set: the accounts can't be read yet")
        accounts = []
    for account in accounts:
        apply_search_schedule(_stored_search_schedule(account), account=account)
    if _archive_due():
        from datetime import datetime, timedelta

        scheduler.add_job(
            _archive,
            "date",
            run_date=datetime.now().astimezone() + timedelta(seconds=CATCH_UP_DELAY_SECONDS),
            id=CATCH_UP_JOB,
            replace_existing=True,
        )
    return scheduler


def _stored_search_schedule(account: str | None = None) -> dict[str, Any]:
    """An account's saved schedule, or "off" if it can't be read — a schedule that can't be read
    is not one to guess at."""
    from ..db import state
    from ..db.session import transaction

    try:
        with transaction(account) as session:
            return dict(state.settings_data(session).get("searchSchedule") or {})
    except Exception:  # noqa: BLE001
        logfire.exception("Couldn't read the scheduled search setting")
        return {}


def stop() -> None:
    """Shut the schedule down, and forget it even if shutting down failed.

    `AsyncIOScheduler.shutdown` posts to the loop it was started on, so a scheduler outliving
    that loop — a test, or a reload — raises "Event loop is closed". The global is cleared either
    way: leaving a scheduler bound to a dead loop in place means every later `start()` hands back
    the dead one, and one failed shutdown becomes every subsequent failure.
    """
    global _scheduler
    if _scheduler is None:
        return
    try:
        _scheduler.shutdown(wait=False)
    except Exception:  # noqa: BLE001 — a scheduler we can't reach is one we must still drop
        logfire.info("Scheduler was already gone with its event loop")
    finally:
        _scheduler = None


def describe() -> list[dict[str, Any]]:
    """What is scheduled and when it next fires, for diagnostics and tests."""
    if _scheduler is None:
        return []
    return [{"id": job.id, "next": str(getattr(job, "next_run_time", None))} for job in _scheduler.get_jobs()]

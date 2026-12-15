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

4 Dec (M5): **where it runs.** With `WERA_SCHEDULER=external` (set by `pnpm dev` and the container)
the schedule lives in its own process, `wera scheduler` (`run_process`), and the API workers start
none: with several workers, each would otherwise run every job once. A Settings change in a worker
can't reach that process's jobs, so the process reads every account's settings once a minute
(`reconcile`) and adds, moves or removes its jobs to match. `apply_*_schedule` are then no-ops in
the workers. Unset — the tests, a single `wera serve` — the schedule stays in the API process and a
save applies at once, as before.
"""

import asyncio
from typing import Any

import logfire
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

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

# 9 Dec (M36): discovery at scale, platform jobs in UTC, each added only when `discovery.<pass>.enabled`.
# Gap searches just after the provider rollup, on the Serper day's fresh meter; adoption after the job APIs'
# harvest (03:30 UTC), so the night's feed postings name their boards; retagging after that.
DISCOVERY_JOBS = {
    "gaps": ("discovery-gaps", 0, 30),
    "adopt": ("discovery-adopt", 5, 0),
    "retag": ("discovery-retag", 5, 30),
}

_scheduler: AsyncIOScheduler | None = None

# 4 Dec (M5): the once-a-minute pass that matches each account's jobs to its settings.
RECONCILE_JOB = "reconcile-accounts"
RECONCILE_SECONDS = 60

# 4 Dec (M5): true only in the `wera scheduler` process, which owns the schedule when it is external.
_owner = False


def external() -> bool:
    """4 Dec (M5): whether the schedule runs in its own process (`WERA_SCHEDULER=external`)."""
    return get_settings().wera_scheduler.strip().lower() == "external"


def _elsewhere() -> bool:
    """4 Dec (M5): this process is an API worker and the schedule belongs to `wera scheduler`."""
    return external() and not _owner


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
        if channels == ["watchlist"] and await asyncio.to_thread(_queued_for_matcher, one):
            continue  # 9 Dec (M34): `wera worker` runs this account's watchlist pass, from the corpus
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
                continue
            if "board_search" in ids:
                await asyncio.to_thread(_digest_after, one, ids["board_search"])


def _queued_for_matcher(account: str) -> bool:
    """9 Dec (M34): an account in corpus mode (`matcher.mode`, or its own) has its morning watchlist pass
    queued for `wera worker` (`match_queue`) instead of run here, one account after another. False — the
    pass runs here — in any other mode, or when the queue can't be written."""
    from ..clock import now_ms
    from ..db.session import transaction
    from ..match import queue
    from ..match import run as matching

    try:
        with transaction(account) as session:
            if matching.mode_for(session) != matching.CORPUS:
                return False
            queue.enqueue(session, [account], now_ms=now_ms(), scheduled=True)
        return True
    except Exception:  # noqa: BLE001 — a queue that can't be written leaves the pass to run here
        logfire.exception("Couldn't queue an account's watchlist pass for the matcher")
        return False


def _digest_after(account: str, run_id: str) -> None:
    """4 Dec (M16): the new-jobs email for a scheduled search, when the account asked for it
    (`after_scheduled_search` decides, and marks the run so a retry never sends twice). Never raises:
    an email that couldn't go is no reason for the scheduler to lose its job."""
    from ..clock import now_ms
    from ..db.session import transaction
    from ..services.email_digest import after_scheduled_search

    try:
        with transaction(account) as session:
            after_scheduled_search(session, account, run_id, now_ms())
    except Exception:  # noqa: BLE001 — logged, never raised into the scheduler
        logfire.exception("The new-jobs email failed for an account")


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
    _add_discovery_jobs(scheduler)
    _add_harvest_jobs(scheduler)
    return scheduler


def _add_discovery_jobs(scheduler: AsyncIOScheduler) -> None:
    """9 Dec (M36): the discovery passes `config/wera.yaml` switches on (all off by default)."""
    from ..config import wera

    cfg = wera().discovery
    switched = {"gaps": cfg.gaps.enabled, "adopt": cfg.saved.enabled, "retag": cfg.retag.enabled}
    for kind, (job_id, hour, minute) in DISCOVERY_JOBS.items():
        if switched[kind]:
            scheduler.add_job(
                _discovery,
                CronTrigger(hour=hour, minute=minute, timezone="UTC"),
                args=[kind],
                id=job_id,
                replace_existing=True,
            )


async def _discovery(kind: str) -> None:
    """9 Dec (M36): one discovery pass (`board_discovery.scheduled`), off the event loop."""
    import asyncio

    from ..services import board_discovery

    try:
        await asyncio.to_thread(board_discovery.scheduled, kind)
    except Exception:  # noqa: BLE001 — logged, never raised into the scheduler
        logfire.exception("Discovery pass {kind} failed", kind=kind)


# 9 Dec (M35): the job APIs' daily bulk harvest into the corpus, and the nightly pre-warm after it.
HARVEST_JOB = "job-api-harvest"
PREWARM_JOB = "job-api-prewarm"


def _add_harvest_jobs(scheduler: AsyncIOScheduler) -> None:
    """9 Dec (M35): the harvest and the pre-warm, in UTC (the meters' days), only with `harvest.enabled`;
    the pre-warm also needs `harvest.prewarm.enabled`. Platform jobs: once for everyone, not per account."""
    from ..config import wera

    cfg = wera().harvest
    if not cfg.enabled:
        return
    scheduler.add_job(
        _harvest, CronTrigger(hour=cfg.hour, minute=cfg.minute, timezone="UTC"), id=HARVEST_JOB, replace_existing=True
    )
    if cfg.prewarm.enabled:
        scheduler.add_job(
            _prewarm,
            CronTrigger(hour=cfg.prewarm.hour, minute=cfg.prewarm.minute, timezone="UTC"),
            id=PREWARM_JOB,
            replace_existing=True,
        )


async def _harvest() -> None:
    """9 Dec (M35): one daily harvest (`crawler.harvest.run`), off the event loop."""
    from ..crawler import harvest

    try:
        await asyncio.to_thread(harvest.run)
    except Exception:  # noqa: BLE001 — logged, never raised into the scheduler
        logfire.exception("The job-API harvest failed")


async def _prewarm() -> None:
    """9 Dec (M35): one nightly pre-warm (`crawler.prewarm.run`), off the event loop."""
    from ..crawler import prewarm

    try:
        await asyncio.to_thread(prewarm.run)
    except Exception:  # noqa: BLE001 — logged, never raised into the scheduler
        logfire.exception("The job-API pre-warm failed")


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
    """Add or remove the daily intake jobs to match the person's setting (SCH-05). At once.

    4 Dec (M5): a no-op in an API worker when the schedule runs in its own process — that process's
    `reconcile` picks the change up within a minute."""
    if _scheduler is None or _elsewhere():
        return
    _set_intake_jobs(_scheduler, enabled)
    logfire.info("Daily intake (watchlist, inbox, open-job sweep) is {state}", state="on" if enabled else "off")


def _set_intake_jobs(scheduler: AsyncIOScheduler, enabled: bool) -> None:
    for job_id in INTAKE_JOBS:
        if scheduler.get_job(job_id) is not None:
            scheduler.remove_job(job_id)
    if enabled:
        _add_intake_jobs(scheduler)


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
    no-op in demo mode, where nothing is scheduled at all. `account` defaults to the one in context.

    4 Dec (M5): also a no-op in an API worker when the schedule runs in its own process; its
    `reconcile` moves the job within a minute."""
    from ..tenancy import current_user

    if _scheduler is None or _elsewhere():
        return
    _set_search_job(_scheduler, account or current_user(), schedule)


def _search_trigger(schedule: dict[str, Any]) -> CronTrigger | None:
    """The trigger a saved schedule asks for, or None when it is off or isn't a schedule."""
    if not schedule.get("enabled"):
        return None
    try:
        return CronTrigger.from_crontab(str(schedule.get("cron") or ""))
    except ValueError:
        return None


def _set_search_job(scheduler: AsyncIOScheduler, account: str, schedule: dict[str, Any]) -> None:
    job_id = search_job_id(account)
    if scheduler.get_job(job_id) is not None:
        scheduler.remove_job(job_id)
    if not schedule.get("enabled"):
        logfire.info("Scheduled search is off")
        return
    cron = str(schedule.get("cron") or "")
    trigger = _search_trigger(schedule)
    if trigger is None:
        logfire.warn("Scheduled search not set: {cron!r} isn't a schedule", cron=cron)
        return
    job = scheduler.add_job(_scheduled_search, trigger, args=[account], id=job_id, replace_existing=True)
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
    """Starts the schedule, or doesn't, in demo mode. Idempotent.

    4 Dec (M5): nor in an API worker when `wera scheduler` runs it (`WERA_SCHEDULER=external`)."""
    global _scheduler
    if get_settings().wera_demo_mode:
        logfire.info("Demo mode: intake is not scheduled")
        return None
    if _elsewhere():
        logfire.info("The schedule runs in its own process (`wera scheduler`)")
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
        _set_search_job(scheduler, account, _stored_search_schedule(account))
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


# ---- 4 Dec (M5): the schedule in its own process ------------------------------------------------


def _accounts_settings() -> dict[str, dict[str, Any]]:
    """Every account's saved settings, in one read. An account with no settings row is not scheduled,
    as in `accounts.scheduled_for`."""
    from sqlalchemy import select

    from ..db.models import SettingsRow
    from ..db.session import transaction
    from ..tenancy import LOCAL

    with transaction(LOCAL) as session:
        rows = session.execute(select(SettingsRow.user_id, SettingsRow.data).execution_options(all_accounts=True))
        return {user_id: dict(data or {}) for user_id, data in rows}


def reconcile(
    scheduler: AsyncIOScheduler | None = None, settings: dict[str, dict[str, Any]] | None = None
) -> dict[str, list[str]]:
    """Match the jobs to what every account has saved: add, move or remove each account's scheduled
    search, and keep the daily intake jobs while any account has them on (4 Dec, M5).

    Run once a minute by `wera scheduler`, because a Settings save lands in an API worker, which can't
    reach this process's jobs. A job whose time hasn't changed is left exactly as it is: removing and
    re-adding it would forget a run missed while the machine slept, which `misfire_grace_time` exists
    to catch. Settings that can't be read change nothing. Returns what changed, by job id.
    """
    changes: dict[str, list[str]] = {"added": [], "moved": [], "removed": []}
    scheduler = scheduler or _scheduler
    if scheduler is None:
        return changes
    if settings is None:
        try:
            settings = _accounts_settings()
        except Exception:  # noqa: BLE001 — a database blip leaves the schedule as it was
            logfire.exception("Couldn't read the accounts' settings; the schedule is unchanged")
            return changes

    # The daily intake is one set of jobs for everyone: `_run_channels` and `_recheck` skip each
    # account that didn't turn it on, so the jobs are wanted while any account has.
    want_intake = any(bool(data.get("scheduledIntake")) for data in settings.values())
    have = [job_id for job_id in INTAKE_JOBS if scheduler.get_job(job_id) is not None]
    if want_intake and len(have) < len(INTAKE_JOBS):
        _set_intake_jobs(scheduler, True)
        changes["added"].extend(job_id for job_id in INTAKE_JOBS if job_id not in have)
    elif not want_intake and have:
        _set_intake_jobs(scheduler, False)
        changes["removed"].extend(have)

    wanted: dict[str, tuple[str, CronTrigger]] = {}
    for account, data in settings.items():
        trigger = _search_trigger(dict(data.get("searchSchedule") or {}))
        if trigger is not None:
            wanted[search_job_id(account)] = (account, trigger)
    for job in scheduler.get_jobs():
        if job.id.startswith(f"{SEARCH_JOB}:") and job.id not in wanted:
            scheduler.remove_job(job.id)
            changes["removed"].append(job.id)
    for job_id, (account, trigger) in wanted.items():
        job = scheduler.get_job(job_id)
        if job is not None and str(job.trigger) == str(trigger):
            continue
        if job is not None:
            scheduler.remove_job(job_id)
        scheduler.add_job(_scheduled_search, trigger, args=[account], id=job_id, replace_existing=True)
        changes["moved" if job is not None else "added"].append(job_id)

    if any(changes.values()):
        logfire.info("Schedule matched to the accounts' settings: {changes}", changes=changes)
    return changes


async def _reconcile_job() -> None:
    """The minute's reconcile: the read off the event loop, the jobs changed on it."""
    try:
        settings = await asyncio.to_thread(_accounts_settings)
    except Exception:  # noqa: BLE001 — logged, never raised into the scheduler
        logfire.exception("Couldn't read the accounts' settings; the schedule is unchanged")
        return
    reconcile(settings=settings)


def _start_up_work() -> None:
    """What the API's lifespan did once per start and must not do once per worker: pick up drafts a
    dead process left half-done (REL-03) and the open-job sweep if it is due (SRCH-13). Both in the
    background, so the schedule is running while they go."""
    from .. import tasks
    from ..main import _sweep_if_due

    async def resume() -> None:
        from ..graphs.application import resume_unfinished

        resumed = await resume_unfinished()
        if resumed:
            logfire.info("Resumed {count} unfinished application thread(s) after restart", count=resumed)

    tasks.spawn(resume(), name="resume:startup")
    _sweep_if_due()


async def run_process(until: asyncio.Event | None = None) -> None:
    """`wera scheduler`: the schedule, alone in its process, until SIGINT or SIGTERM (or `until`).

    In demo mode nothing is scheduled, but the process stays up: `pnpm dev` and the container stop
    all of WERA when any one process exits.
    """
    import contextlib
    import signal

    from .. import tasks

    global _owner
    loop = asyncio.get_running_loop()
    tasks.bind(loop)
    until = until or asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        # Not the main thread (a test), or Windows: then only `until` stops it.
        with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
            loop.add_signal_handler(sig, until.set)
    _owner = True
    try:
        started = start()
        if started is not None:
            reconcile(started)
            started.add_job(_reconcile_job, IntervalTrigger(seconds=RECONCILE_SECONDS), id=RECONCILE_JOB, replace_existing=True)
            logfire.info("Scheduler process running; settings are matched every {seconds}s", seconds=RECONCILE_SECONDS)
        _start_up_work()
        await until.wait()
    finally:
        stop()
        await tasks.adrain()
        _owner = False

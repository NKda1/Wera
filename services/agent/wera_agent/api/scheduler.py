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

15 Dec (M44): **jobs that say when they didn't run.** Every job goes through one wrapper
(`services.job_runs.tracked`): it runs only on the scheduler holding the Redis lock (`services.leader`,
so a laptop and the container on one Supabase don't both run it), writes a `job_runs` row (ok, failed,
skipped), refreshes the heartbeat `/healthz?deep=1` reads, and emails the admins when a job fails. A
watchdog every 15 minutes does the same for a job that missed its slot by more than two hours. Every
trigger names its zone: UTC for the platform's jobs, `scheduler.timezone` (config/wera.yaml) for the
daily intake and each scheduled search. An account whose channel is off is skipped, not refused; an
account with a run already going is tried once more ten minutes later. `reconcile` also adds and
removes the harvest, pre-warm and discovery jobs when config/wera.yaml changes, and start-up catches up
a backup, rollup or harvest whose last good run is more than a day old. The inbox is read once per slot
for every account and each message routed by its plus-tag (`services.inbox_routing`).
"""

import asyncio
import functools
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import logfire
from apscheduler.events import EVENT_JOB_MISSED
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from ..clock import iso, now_ms
from ..services import job_runs, leader
from ..settings import get_settings

# SCH-01. The person's time, because "06:30" means their morning: `scheduler.timezone` (15 Dec, M44).
WATCHLIST_HOUR, WATCHLIST_MINUTE = 6, 30
INBOX_HOURS = "7-22/3"

# SRCH-13: the lifecycle sweep, after the watchlist rather than before it — the watchlist's fresh
# feed answers confirm a chunk of the estate for free, which is that many fewer HTTP checks.
# 07:20, not 07:00: the inbox check runs at 07:00 too, and the two were scheduled on the same minute.
RECHECK_HOUR, RECHECK_MINUTE = 7, 20

# REL-05: the nightly database backup, before the morning's jobs start writing. UTC (15 Dec, M44).
BACKUP_HOUR, BACKUP_MINUTE = 3, 0
BACKUP_JOB = "nightly-backup"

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

# 15 Dec (M45): the balance check, every six hours, at a minute the other platform jobs leave free.
BALANCE_HOURS, BALANCE_MINUTE = "*/6", 40
BALANCE_JOB = "balance-check"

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

# 15 Dec (M44): the jobs' names in `job_runs`, the lock's renewal, the watchdog, and the retry after a clash.
WATCHLIST_JOB, INBOX_JOB, RECHECK_JOB = "morning-watchlist", "inbox-check", "daily-recheck"
LEADER_JOB = "scheduler-leader"
WATCHDOG_JOB = "scheduler-watchdog"
WATCHDOG_MINUTES = 15
RETRY_AFTER = timedelta(minutes=10)
# Jobs that are the schedule's own machinery, not work: never tracked, never watched.
MACHINERY = frozenset({LEADER_JOB, WATCHDOG_JOB, "reconcile-accounts"})
# When the watchdog first saw each job (from start-up): a slot before it is none of its business.
_seen: dict[str, datetime] = {}
# The last slot reported missed for each job, so one slot is alerted once.
_reported: dict[str, datetime] = {}
# config/wera.yaml's mtime as the reconcile last saw it (`_reload_config_if_changed`).
_config_mtime: int | None = None


def intake_timezone() -> str:
    """15 Dec (M44): the zone of the daily intake and the scheduled searches (`scheduler.timezone`). A
    zone that isn't one falls back to Europe/London, said once, rather than stopping the schedule."""
    from zoneinfo import ZoneInfo

    from ..config import wera

    zone = (wera().scheduler.timezone or "").strip() or "Europe/London"
    try:
        ZoneInfo(zone)
    except Exception:  # noqa: BLE001 — ZoneInfoNotFoundError, ValueError
        logfire.warn("scheduler.timezone {zone!r} isn't a time zone; using Europe/London", zone=zone)
        return "Europe/London"
    return zone


def external() -> bool:
    """4 Dec (M5): whether the schedule runs in its own process (`WERA_SCHEDULER=external`)."""
    return get_settings().wera_scheduler.strip().lower() == "external"


def _elsewhere() -> bool:
    """4 Dec (M5): this process is an API worker and the schedule belongs to `wera scheduler`."""
    return external() and not _owner


def _job_name(channels: list[str], key: str, account: str | None) -> str:
    """15 Dec (M44): the `job_runs` name of a pass over `channels`."""
    if key == "searchSchedule":
        return search_job_id(account)
    return {"watchlist": WATCHLIST_JOB, "email_alert": INBOX_JOB}.get("+".join(channels), "+".join(channels))


async def _run_channels(
    channels: list[str],
    *,
    key: str = "scheduledIntake",
    account: str | None = None,
    job: str | None = None,
    retry: bool = False,
    prefetched: list[tuple[int, bytes]] | None = None,
) -> None:
    """One scheduled pass, for each account that switched it on (M2). An account's failure is caught,
    recorded and counted, never raised: a scheduled run that raises would kill the job, and the next
    morning would be silent.

    15 Dec (M44): each account's outcome is a `job_runs` row (`_account_done`). The channels its profile
    has off are left out before the run starts, and with none left it is skipped (it used to raise
    `NO_CHANNELS` into a log nobody read). A run already going (`RUN_ACTIVE`) is tried once more in ten
    minutes (`_retry_later`), then skipped. `prefetched` is the inbox job's routed mail for this account.
    """
    from ..services.accounts import account_ids, scheduled_for

    job = job or _job_name(channels, key, account)
    for one in [account] if account else account_ids():
        if not scheduled_for(one, key):
            if account and (run := job_runs.current()) is not None:
                run.count("notScheduled")
            continue
        started = iso(now_ms())
        if channels == ["watchlist"] and await asyncio.to_thread(_queued_for_matcher, one):
            # 9 Dec (M34): `wera worker` runs this account's watchlist pass, from the corpus
            await asyncio.to_thread(_account_done, job, one, job_runs.OK, started=started, detail={"queued": "matcher"})
            continue
        status, error, detail = await _run_for(one, channels, key=key, job=job, retry=retry, prefetched=prefetched)
        await asyncio.to_thread(_account_done, job, one, status, started=started, error=error, detail=detail)


async def _run_for(
    account: str,
    channels: list[str],
    *,
    key: str,
    job: str,
    retry: bool,
    prefetched: list[tuple[int, bytes]] | None,
) -> tuple[str, str | None, dict[str, Any]]:
    """15 Dec (M44): one account's pass: (status, error, detail) for its `job_runs` row. Never raises."""
    from ..db.session import transaction
    from ..errors import ApiError
    from ..graphs import intake
    from ..services.store import Store
    from ..sources.provider_guard import scheduled_run
    from ..tenancy import acting_for

    with acting_for(account):
        try:
            with transaction() as session:
                store = Store(session)
                on = store.enabled_channels(channels)
                if not on:
                    return job_runs.SKIPPED, None, {"reason": "channel off in the search profile", "channels": channels}
                ids = store.start_runs(on, scheduled=True)
        except ApiError as exc:
            if exc.code == "PLAN_LIMIT":  # 15 Dec (M47): the plan's searches a day are used — not a failure
                return job_runs.SKIPPED, None, {"reason": exc.message}
            if exc.code == "SEARCH_PAUSED":  # 15 Dec (M45): an admin's kill switch, not a failure to alert on
                return job_runs.SKIPPED, None, {"reason": exc.message}
            if exc.code == "NOT_SEEDED":  # 20 Dec: started fresh on a new CV and left onboarding before the profile
                return job_runs.SKIPPED, None, {"reason": "setup not finished: no search profile yet"}
            if exc.code != "RUN_ACTIVE":
                return job_runs.FAILED, f"{exc.code}: {exc.message}", {}
            if retry:
                return job_runs.SKIPPED, None, {"reason": "a run was still going ten minutes later"}
            at = _retry_later(channels, key=key, account=account, job=job, prefetched=prefetched)
            return job_runs.SKIPPED, None, {"reason": "a run was already going", "retryAt": at}
        except Exception as exc:  # noqa: BLE001 — recorded, never raised into the scheduler
            logfire.exception("Scheduled intake for {channels} couldn't start for an account", channels=channels)
            return job_runs.FAILED, job_runs.describe_error(exc), {}
        token = intake.PREFETCHED.set(prefetched) if prefetched is not None else None
        try:
            # 31 Nov: a scheduled run's guards keep the share the interactive searches leave back for it.
            with scheduled_run():
                await asyncio.to_thread(intake.run, on, ids)
        except Exception as exc:  # noqa: BLE001 — recorded, never raised into the scheduler
            logfire.exception("Scheduled intake for {channels} failed for an account", channels=channels)
            return job_runs.FAILED, job_runs.describe_error(exc), {"runs": sorted(ids.values())}
        finally:
            if token is not None:
                intake.PREFETCHED.reset(token)
    if "board_search" in ids:
        await asyncio.to_thread(_digest_after, account, ids["board_search"])
    detail: dict[str, Any] = {"runs": sorted(ids.values())}
    if prefetched is not None:
        detail["messages"] = len(prefetched)
    return job_runs.OK, None, detail


def _account_done(
    job: str, account: str, status: str, *, started: str, error: str | None = None, detail: dict[str, Any] | None = None
) -> None:
    """15 Dec (M44): one account's outcome. A job that is this account's alone (a scheduled search, a
    retry) takes it as its own; a job for every account gets a row per account, and fails — and alerts —
    when any account did."""
    run = job_runs.current()
    if run is not None and run.account == account:
        run.detail.update(detail or {})
        if status == job_runs.FAILED:
            run.fail(error or "failed")
        elif status == job_runs.SKIPPED:
            run.status = job_runs.SKIPPED
        return
    job_runs.record(job, account=account, status=status, started_at=started, error=error, detail=detail)
    if run is not None:
        run.count({job_runs.OK: "accountsOk", job_runs.FAILED: "accountsFailed", job_runs.SKIPPED: "accountsSkipped"}[status])
        if status == job_runs.FAILED:
            run.fail(f"{run.detail['accountsFailed']} account(s) failed; the last: {error}")


def _retry_later(
    channels: list[str], *, key: str, account: str, job: str, prefetched: list[tuple[int, bytes]] | None
) -> str | None:
    """15 Dec (M44): one more try in ten minutes for an account whose run clashed with one already going.
    The time it is due, or None when there is no running schedule to add it to (a test calling directly)."""
    if _scheduler is None:
        return None
    at = datetime.now(UTC) + RETRY_AFTER
    body = functools.partial(_run_channels, channels, key=key, account=account, job=job, retry=True, prefetched=prefetched)
    _scheduler.add_job(
        job_runs.tracked,
        "date",
        run_date=at,
        args=[f"{job}:retry", body],
        kwargs={"account": account},
        id=f"retry:{job}:{account}",
        replace_existing=True,
    )
    return at.isoformat()


def _queued_for_matcher(account: str) -> bool:
    """9 Dec (M34): an account in corpus mode (`matcher.mode`, or its own) has its morning watchlist pass
    queued for `wera worker` (`match_queue`) instead of run here, one account after another. False — the
    pass runs here — in any other mode, when no worker runs (`WERA_MATCHER`, 21 Dec), or when the queue
    can't be written."""
    from ..clock import now_ms
    from ..db.session import transaction
    from ..match import queue
    from ..match import run as matching
    from ..settings import get_settings

    if not get_settings().wera_matcher:
        return False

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
INTAKE_JOBS = (WATCHLIST_JOB, INBOX_JOB, RECHECK_JOB)


def build(*, intake: bool = False) -> AsyncIOScheduler:
    """The schedule, configured but not running.

    Separate from `start` because starting an asyncio scheduler needs a running event loop,
    which the app's lifespan has and a test asserting on cron fields shouldn't need. Backups and
    the telemetry archive are always on; the daily intake jobs only with `intake` (SCH-05).

    15 Dec (M44): every trigger names its zone — UTC here, `scheduler.timezone` for the intake.
    """
    scheduler = AsyncIOScheduler(job_defaults={"coalesce": True, "misfire_grace_time": GRACE_SECONDS, "max_instances": 1})
    if intake:
        _add_intake_jobs(scheduler)
    scheduler.add_job(
        _backup,
        CronTrigger(hour=BACKUP_HOUR, minute=BACKUP_MINUTE, timezone="UTC"),
        id=BACKUP_JOB,
        replace_existing=True,
    )
    scheduler.add_job(
        _archive,
        CronTrigger(hour=ARCHIVE_HOUR, minute=ARCHIVE_MINUTE, timezone="UTC"),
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
    # 15 Dec (M45): the providers' balances and the database's size, every six hours (UTC). Hosted only: it asks
    # OpenRouter and Firecrawl, and a self-hosted install sends nothing out on its own until asked (SCH-05).
    if get_settings().wera_hosted:
        scheduler.add_job(
            _balances,
            CronTrigger(hour=BALANCE_HOURS, minute=BALANCE_MINUTE, timezone="UTC"),
            id=BALANCE_JOB,
            replace_existing=True,
        )
    _match_platform_jobs(scheduler, {"added": [], "moved": [], "removed": []})
    # 15 Dec (M44): a run APScheduler gave up on (later than the grace) is recorded and alerted.
    scheduler.add_listener(_on_missed, EVENT_JOB_MISSED)
    return scheduler


# 9 Dec (M35): the job APIs' daily bulk harvest into the corpus, and the nightly pre-warm after it.
HARVEST_JOB = "job-api-harvest"
PREWARM_JOB = "job-api-prewarm"
# 15 Dec (M44): the platform jobs config/wera.yaml switches on and off, which `reconcile` keeps in step.
SWITCHED_JOBS = (*(job_id for job_id, _h, _m in DISCOVERY_JOBS.values()), HARVEST_JOB, PREWARM_JOB)


def _platform_jobs() -> dict[str, tuple[Callable[..., Any], CronTrigger, list[Any]]]:
    """The switched platform jobs config/wera.yaml asks for now, in UTC (the meters' days): the discovery
    passes with `discovery.<pass>.enabled` (9 Dec, M36), the harvest with `harvest.enabled` and the
    pre-warm with `harvest.prewarm.enabled` too (9 Dec, M35). Once for everyone, not per account."""
    from ..config import wera

    cfg = wera()
    wanted: dict[str, tuple[Callable[..., Any], CronTrigger, list[Any]]] = {}
    switched = {"gaps": cfg.discovery.gaps.enabled, "adopt": cfg.discovery.saved.enabled, "retag": cfg.discovery.retag.enabled}
    for kind, (job_id, hour, minute) in DISCOVERY_JOBS.items():
        if switched[kind]:
            wanted[job_id] = (_discovery, CronTrigger(hour=hour, minute=minute, timezone="UTC"), [kind])
    harvest = cfg.harvest
    if harvest.enabled:
        wanted[HARVEST_JOB] = (_harvest, CronTrigger(hour=harvest.hour, minute=harvest.minute, timezone="UTC"), [])
        if harvest.prewarm.enabled:
            trigger = CronTrigger(hour=harvest.prewarm.hour, minute=harvest.prewarm.minute, timezone="UTC")
            wanted[PREWARM_JOB] = (_prewarm, trigger, [])
    return wanted


def _match_platform_jobs(scheduler: AsyncIOScheduler, changes: dict[str, list[str]]) -> None:
    """15 Dec (M44): add, move or remove the switched platform jobs to match config/wera.yaml, leaving
    an unchanged one exactly as it is."""
    wanted = _platform_jobs()
    for job_id in SWITCHED_JOBS:
        job = scheduler.get_job(job_id)
        if job_id not in wanted:
            if job is not None:
                scheduler.remove_job(job_id)
                changes["removed"].append(job_id)
            continue
        func, trigger, args = wanted[job_id]
        if job is not None and str(job.trigger) == str(trigger):
            continue
        if job is not None:
            scheduler.remove_job(job_id)
        scheduler.add_job(func, trigger, args=args, id=job_id, replace_existing=True)
        changes["moved" if job is not None else "added"].append(job_id)


async def _discovery(kind: str) -> None:
    """9 Dec (M36): one discovery pass (`board_discovery.scheduled`), off the event loop."""
    from ..services import board_discovery

    await job_runs.tracked(DISCOVERY_JOBS[kind][0], asyncio.to_thread, board_discovery.scheduled, kind)


async def _harvest() -> None:
    """9 Dec (M35): one daily harvest (`crawler.harvest.run`), off the event loop."""
    from ..crawler import harvest

    await job_runs.tracked(HARVEST_JOB, asyncio.to_thread, harvest.run)


async def _prewarm() -> None:
    """9 Dec (M35): one nightly pre-warm (`crawler.prewarm.run`), off the event loop."""
    from ..crawler import prewarm

    await job_runs.tracked(PREWARM_JOB, asyncio.to_thread, prewarm.run)


async def _intake(channels: list[str]) -> None:
    """15 Dec (M44): the daily watchlist or inbox job, tracked. The inbox reads the shared mailbox once
    and routes its mail (`_inbox_pass`)."""
    if channels == ["email_alert"]:
        await job_runs.tracked(INBOX_JOB, _inbox_pass)
    else:
        await job_runs.tracked(_job_name(channels, "scheduledIntake", None), _run_channels, channels)


async def _inbox_pass() -> None:
    """15 Dec (M44): the inbox, read once for everyone (`inbox_routing.collect`), each message to the
    account its plus-tag names, through that account's own intake. Untagged mail, and mail for a tag no
    account has, is skipped and counted in the job's `detail`. A mailbox that is the `local` account's
    alone keeps the old per-account read, tags or none."""
    from ..services import inbox_routing

    if await asyncio.to_thread(inbox_routing.single_mailbox):
        await _run_channels(["email_alert"], job=INBOX_JOB)
        return
    run = job_runs.current()
    routed = await asyncio.to_thread(inbox_routing.collect)
    if run is not None:
        run.detail.update(routed.counts())
    if "INBOX_NOT_CONFIGURED" in routed.errors:
        if run is not None:
            run.skip("the alerts mailbox isn't configured (ALERTS_IMAP_*)")
        return
    if routed.errors and not routed.checked:
        raise RuntimeError(f"The alerts mailbox couldn't be read: {', '.join(routed.errors)}")
    for account, messages in routed.by_account.items():
        await _run_channels(["email_alert"], account=account, job=INBOX_JOB, prefetched=messages)
    await asyncio.to_thread(inbox_routing.save_last_uid, routed.last_uid)


def _add_intake_jobs(scheduler: AsyncIOScheduler) -> None:
    zone = intake_timezone()
    scheduler.add_job(
        _intake,
        CronTrigger(hour=WATCHLIST_HOUR, minute=WATCHLIST_MINUTE, timezone=zone),
        # The watchlist alone. `board_search` is deliberately absent — see the module docstring.
        args=[["watchlist"]],
        id=WATCHLIST_JOB,
        replace_existing=True,
    )
    scheduler.add_job(
        _intake,
        CronTrigger(hour=INBOX_HOURS, minute=0, timezone=zone),
        args=[["email_alert"]],
        id=INBOX_JOB,
        replace_existing=True,
    )
    scheduler.add_job(
        _recheck,
        CronTrigger(hour=RECHECK_HOUR, minute=RECHECK_MINUTE, timezone=zone),
        id=RECHECK_JOB,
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

    15 Dec (M44): tracked as the account's own job (`scheduled-search:<account>`).
    """
    from ..tenancy import current_user

    account = account or current_user()
    body = functools.partial(_run_channels, ["board_search"], key="searchSchedule", account=account)
    with logfire.span("scheduled search"):
        await job_runs.tracked(search_job_id(account), body, account=account)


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
        # 15 Dec (M44): in `scheduler.timezone`, as the daily intake is.
        return CronTrigger.from_crontab(str(schedule.get("cron") or ""), timezone=intake_timezone())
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
    trigger = _search_trigger(schedule)
    if trigger is None:
        return None
    now = datetime.now().astimezone()
    at = trigger.get_next_fire_time(None, now)
    return at.isoformat() if at else None


async def _recheck() -> None:
    """SRCH-13: ask whether the jobs WERA already found still exist. Free, and its own job
    rather than a channel — it fetches nothing new, so it has no `intake_runs` row to write.

    15 Dec (M44): tracked, with a row per account."""
    await job_runs.tracked(RECHECK_JOB, _recheck_accounts)


async def _recheck_accounts() -> None:
    from ..graphs import recheck
    from ..services.accounts import account_ids, scheduled_for
    from ..tenancy import acting_for

    for account in account_ids():
        if not scheduled_for(account, "scheduledIntake"):
            continue
        started = iso(now_ms())
        with acting_for(account):
            try:
                await recheck.run_async()
            except Exception as exc:  # noqa: BLE001 — recorded, never raised into the scheduler
                logfire.exception("Lifecycle sweep failed for an account")
                await asyncio.to_thread(
                    _account_done, RECHECK_JOB, account, job_runs.FAILED, started=started, error=job_runs.describe_error(exc)
                )
                continue
        await asyncio.to_thread(_account_done, RECHECK_JOB, account, job_runs.OK, started=started)


async def _backup() -> None:
    """REL-05: tonight's `pg_dump`. Off the event loop, since a dump can take a while.
    15 Dec (M48): then its copy to S3 (`backup.nightly`; `backup-upload` is skipped without a bucket)."""
    from ..db.backup import nightly

    await job_runs.tracked(BACKUP_JOB, asyncio.to_thread, nightly)


async def _snapshot_provider_day() -> None:
    """Phase 6: yesterday's Redis meters, written as the day's totals. Without Redis there is nothing to read,
    and the account rows written at each call already hold the day (15 Dec, M44: recorded as skipped)."""
    await job_runs.tracked(ROLLUP_JOB, _rollup)


async def _rollup() -> None:
    from ..errors import ApiError
    from ..services import provider_rollups
    from ..sources import targets

    try:
        redis = await asyncio.to_thread(targets.connect)
    except ApiError as exc:
        if (run := job_runs.current()) is not None:
            run.skip(f"no Redis to read ({exc.code})")
        return
    await asyncio.to_thread(provider_rollups.snapshot, redis, provider_rollups.yesterday_utc())


async def _balances() -> None:
    """15 Dec (M45): OpenRouter's key credit, Firecrawl's credits, Serper's month and the database's size, with
    the admins emailed when one runs low (`services.balances`). Off the event loop: it asks two hosts."""
    from ..services import balances

    await job_runs.tracked(BALANCE_JOB, asyncio.to_thread, balances.check)


async def _archive() -> None:
    """OBS-01: copy Logfire's new records into `telemetry.records`. Without a read token there is
    nothing to do, and that is said once rather than raised (15 Dec, M44: recorded as skipped)."""
    await job_runs.tracked(ARCHIVE_JOB, _archive_body)


async def _archive_body() -> None:
    from ..services import telemetry_archive

    reason = telemetry_archive.refusal()
    if reason:
        logfire.info("Telemetry archive skipped: {reason}", reason=reason)
        if (run := job_runs.current()) is not None:
            run.skip(reason)
        return
    await asyncio.to_thread(telemetry_archive.archive)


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
        scheduler.add_job(
            _archive,
            "date",
            run_date=datetime.now().astimezone() + timedelta(seconds=CATCH_UP_DELAY_SECONDS),
            id=CATCH_UP_JOB,
            replace_existing=True,
        )
    _add_catch_ups(scheduler)
    return scheduler


# 15 Dec (M44): the daily platform jobs caught up at start-up when their last ok run is over a day old.
CATCH_UPS: dict[str, Callable[[], Any]] = {BACKUP_JOB: _backup, ROLLUP_JOB: _snapshot_provider_day, HARVEST_JOB: _harvest}


def _add_catch_ups(scheduler: AsyncIOScheduler) -> list[str]:
    """15 Dec (M44): as the telemetry archive's catch-up (`_archive_due`), for the backup, the provider
    rollup and the harvest (when it is scheduled): each runs once a minute after start-up when its last
    ok run in `job_runs` is more than a day old. A laptop asleep at 03:00 every night still gets a backup
    — `misfire_grace_time` forgets a run an hour late, and the in-memory job store forgets it at a restart."""
    added: list[str] = []
    for job_id, func in CATCH_UPS.items():
        if scheduler.get_job(job_id) is None or not job_runs.catch_up_due(job_id):
            continue
        scheduler.add_job(
            func,
            "date",
            run_date=datetime.now().astimezone() + timedelta(seconds=CATCH_UP_DELAY_SECONDS),
            id=f"{job_id}-catch-up",
            replace_existing=True,
        )
        added.append(job_id)
    if added:
        logfire.info("Catching up {jobs}: their last good run is more than a day old", jobs=added)
    return added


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

    # 15 Dec (M44): the intake jobs follow a changed `scheduler.timezone`, and the switched platform jobs
    # follow config/wera.yaml, without a restart.
    _reload_config_if_changed()
    try:
        zone = intake_timezone()
        stale = [j for j in INTAKE_JOBS if (job := scheduler.get_job(j)) is not None and str(job.trigger.timezone) != zone]
        if stale:
            _set_intake_jobs(scheduler, True)
            changes["moved"].extend(stale)
        _match_platform_jobs(scheduler, changes)
    except Exception:  # noqa: BLE001 — a config that won't load leaves those jobs as they were
        logfire.exception("Couldn't match the platform jobs to config/wera.yaml")

    if any(changes.values()):
        logfire.info("Schedule matched to the accounts' settings: {changes}", changes=changes)
    return changes


def _reload_config_if_changed() -> None:
    """15 Dec (M44): `wera()` is read once per process; the scheduler process reads config/wera.yaml
    again when its mtime moves, so switching the harvest or a discovery pass on needs no restart."""
    global _config_mtime
    from ..config import CONFIG_DIR, wera

    try:
        mtime = (CONFIG_DIR / "wera.yaml").stat().st_mtime_ns
    except OSError:
        return
    if _config_mtime is not None and mtime != _config_mtime:
        wera.cache_clear()
        logfire.info("config/wera.yaml changed; the schedule is matched to it")
    _config_mtime = mtime


# ---- 15 Dec (M44): the lock, the heartbeat and the watchdog --------------------------------------


async def _leader_tick() -> None:
    """Every `leader.RENEW_SECONDS`: renew (or try to take) the lock; the holder beats the heartbeat."""
    held = leader.current()
    if held is not None:
        await asyncio.to_thread(held.tick)
    if leader.is_leader():
        await asyncio.to_thread(job_runs.beat)


def watch(scheduler: AsyncIOScheduler, now: datetime | None = None) -> list[str]:
    """One watchdog pass: each cron job whose last slot (since this scheduler first saw the job) is more
    than two hours behind with no run is recorded `missed` and alerted, once per slot. Returns the jobs."""
    now = now or datetime.now(UTC)
    missed: list[str] = []
    for job in scheduler.get_jobs():
        if job.id in MACHINERY or not isinstance(job.trigger, CronTrigger):
            continue
        since = _seen.setdefault(job.id, now)
        slot = job_runs.missed_slot(job.id, job.trigger, now, since=since)
        if slot is None or _reported.get(job.id) == slot:
            continue
        _reported[job.id] = slot
        missed.append(job.id)
        job_runs.record(job.id, status=job_runs.MISSED, detail={"slot": slot.isoformat()})
        job_runs.alert(job.id, f"missed its {slot.isoformat()} slot by more than two hours")
    return missed


async def _watchdog() -> None:
    if not leader.is_leader() or _scheduler is None:
        return
    try:
        await asyncio.to_thread(watch, _scheduler)
    except Exception:  # noqa: BLE001 — logged, never raised into the scheduler
        logfire.exception("The scheduler watchdog failed")


def _on_missed(event: Any) -> None:
    """APScheduler gave up on a run (later than `misfire_grace_time`): recorded and alerted."""
    job_id = str(getattr(event, "job_id", ""))
    if not job_id or job_id in MACHINERY or not leader.is_leader():
        return
    slot = getattr(event, "scheduled_run_time", None)
    job_runs.record(job_id, status=job_runs.MISSED, detail={"slot": str(slot), "by": "apscheduler"})
    job_runs.alert(job_id, f"missed its {slot} slot")


def _add_machinery(scheduler: AsyncIOScheduler) -> None:
    """The lock's renewal and the watchdog, for `wera scheduler`; every job seen from now."""
    now = datetime.now(UTC)
    _seen.clear()
    _reported.clear()
    for job in scheduler.get_jobs():
        _seen[job.id] = now
    scheduler.add_job(_leader_tick, IntervalTrigger(seconds=leader.RENEW_SECONDS), id=LEADER_JOB, replace_existing=True)
    scheduler.add_job(_watchdog, IntervalTrigger(minutes=WATCHDOG_MINUTES), id=WATCHDOG_JOB, replace_existing=True)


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

    if not leader.is_leader():
        # 15 Dec (M44): the scheduler holding the lock did this when it started.
        logfire.info("Start-up work left to the scheduler holding the lock")
        return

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
        # 15 Dec (M44): the lock first, so a second scheduler never runs a job before it knows it waits.
        if not get_settings().wera_demo_mode:
            await asyncio.to_thread(leader.start)
        started = start()
        if started is not None:
            reconcile(started)
            started.add_job(_reconcile_job, IntervalTrigger(seconds=RECONCILE_SECONDS), id=RECONCILE_JOB, replace_existing=True)
            _add_machinery(started)
            if leader.is_leader():
                job_runs.beat()
            logfire.info("Scheduler process running; settings are matched every {seconds}s", seconds=RECONCILE_SECONDS)
        _start_up_work()
        await until.wait()
    finally:
        stop()
        leader.stop()
        await tasks.adrain()
        _owner = False

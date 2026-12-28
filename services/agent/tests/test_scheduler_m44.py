"""15 Dec (M44): crons that run, say when they didn't, and an alerts address per account.

The lock (two schedulers, one runs), the `job_runs` rows, the alert to the admins, the watchdog's
missed slot, the inbox channel skipped rather than refused, the retry after a clash, the reconcile
following config/wera.yaml, and the shared mailbox read once and routed by plus-tag.
"""

import asyncio
import time
from datetime import UTC, datetime

import fakeredis
import pytest
from sqlalchemy import select

from wera_agent.api import scheduler
from wera_agent.config import HarvestConfig, wera
from wera_agent.db.models import JobRunRow
from wera_agent.db.session import transaction
from wera_agent.graphs import intake
from wera_agent.services import accounts, inbox_routing, job_runs, leader
from wera_agent.services.store import Store
from wera_agent.settings import get_settings
from wera_agent.sources import inbox
from wera_agent.tenancy import LOCAL


@pytest.fixture(autouse=True)
def clean_state():
    leader.install(None)
    job_runs._alerted.clear()
    job_runs._heartbeat.clear()
    scheduler._seen.clear()
    scheduler._reported.clear()
    yield
    leader.install(None)


@pytest.fixture
def redis():
    return fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)


def rows(job: str | None = None) -> list[JobRunRow]:
    with transaction(LOCAL) as session:
        query = select(JobRunRow).order_by(JobRunRow.id)
        if job is not None:
            query = query.where(JobRunRow.job == job)
        return list(session.scalars(query))


# ---- the lock --------------------------------------------------------------------------------------


class TestTheLock:
    def test_two_schedulers_only_one_runs_a_job(self, client, redis):  # noqa: ARG002
        first, second = leader.Leader(redis, owner="laptop"), leader.Leader(redis, owner="container")
        assert first.tick() is True and second.tick() is False
        ran: list[str] = []

        async def job() -> None:
            ran.append("ran")

        for who in (first, second):
            leader.install(who)
            asyncio.run(job_runs.tracked("lock-test", job))
        assert ran == ["ran"]
        assert [r.status for r in rows("lock-test")] == [job_runs.OK]  # the waiter writes nothing

    def test_renewal_keeps_it_and_a_dead_holders_lock_is_taken_over(self, redis):
        first = leader.Leader(redis, owner="laptop", ttl_ms=100)
        second = leader.Leader(redis, owner="container", ttl_ms=100)
        assert first.tick() and first.tick()  # renewing is still holding
        assert second.tick() is False
        time.sleep(0.25)  # the laptop stops renewing (asleep, killed)
        assert second.tick() is True
        assert first.tick() is False and first.held is False

    def test_release_hands_it_over_at_once(self, redis):
        first, second = leader.Leader(redis, owner="a"), leader.Leader(redis, owner="b")
        first.tick()
        first.release()
        assert second.tick() is True

    def test_without_redis_every_job_runs(self):
        leader.install(None)
        assert leader.is_leader() is True
        assert leader.start() is None  # the suite's REDIS_URL answers nothing


# ---- job_runs and alerts ---------------------------------------------------------------------------


@pytest.fixture
def sent(monkeypatch):
    out: list[tuple[str, str]] = []
    monkeypatch.setenv("ADMIN_EMAILS", "ops@example.com")
    get_settings.cache_clear()
    monkeypatch.setattr("wera_agent.services.email.send", lambda to, subject, html, text, **_: out.append((to, subject)) or True)
    return out


class TestTheRecord:
    def test_ok_failed_and_skipped_rows(self, client, sent):  # noqa: ARG002
        async def fine() -> None:
            job_runs.current().count("things", 3)

        async def broken() -> None:
            raise RuntimeError("disk full")

        async def idle() -> None:
            job_runs.current().skip("nothing to do")

        asyncio.run(job_runs.tracked("a-job", fine))
        asyncio.run(job_runs.tracked("b-job", broken))
        asyncio.run(job_runs.tracked("c-job", idle))
        a, b, c = rows("a-job")[0], rows("b-job")[0], rows("c-job")[0]
        assert (a.status, a.detail) == ("ok", {"things": 3}) and a.finished_at
        assert b.status == "failed" and "RuntimeError: disk full" in b.error
        assert c.status == "skipped" and c.detail == {"reason": "nothing to do"}
        assert job_runs.heartbeat() is not None  # each run beats

    def test_a_failure_alerts_the_admins_once_in_six_hours(self, client, sent):  # noqa: ARG002
        async def broken() -> None:
            raise RuntimeError("pg_dump missing")

        asyncio.run(job_runs.tracked("nightly-backup", broken))
        asyncio.run(job_runs.tracked("nightly-backup", broken))
        assert sent == [("ops@example.com", "WERA: scheduled job nightly-backup failed")]
        assert len(rows("nightly-backup")) == 2  # both recorded, one email

    def test_the_real_backup_job_is_recorded(self, client, sent, monkeypatch):  # noqa: ARG002
        def boom() -> None:
            raise OSError("no pg_dump")

        monkeypatch.setattr("wera_agent.db.backup.backup", boom)
        asyncio.run(scheduler._backup())  # never raises
        assert rows(scheduler.BACKUP_JOB)[0].status == "failed" and len(sent) == 1

    def test_catch_up_only_after_a_day_without_a_good_run(self, client):  # noqa: ARG002
        from wera_agent.clock import iso, now_ms

        assert job_runs.catch_up_due("nightly-backup") is False  # never run: its slot is soon enough
        job_runs.record("nightly-backup", status="failed")
        assert job_runs.catch_up_due("nightly-backup") is True  # failed and never succeeded
        job_runs.record("nightly-backup", status="ok", started_at=iso(now_ms() - 2 * 86_400_000))
        assert job_runs.catch_up_due("nightly-backup") is True
        job_runs.record("nightly-backup", status="ok")
        assert job_runs.catch_up_due("nightly-backup") is False
        pending = scheduler.build()
        job_runs.record(scheduler.ROLLUP_JOB, status="ok", started_at=iso(now_ms() - 3 * 86_400_000))
        assert scheduler._add_catch_ups(pending) == [scheduler.ROLLUP_JOB]
        assert pending.get_job(f"{scheduler.ROLLUP_JOB}-catch-up") is not None


class TestTheWatchdog:
    def test_a_slot_missed_by_more_than_two_hours_is_recorded_and_alerted_once(self, client, sent):  # noqa: ARG002
        pending = scheduler.build()
        started = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
        scheduler._seen[scheduler.BACKUP_JOB] = started
        # 05:30 the next day: the 03:00 UTC backup is 2.5 h late with no run.
        now = datetime(2026, 12, 15, 5, 30, tzinfo=UTC)
        missed = scheduler.watch(pending, now)
        assert scheduler.BACKUP_JOB in missed
        assert [r.status for r in rows(scheduler.BACKUP_JOB)] == ["missed"]
        assert (
            "ops@example.com",
            f"WERA: scheduled job {scheduler.BACKUP_JOB} missed its 2026-12-15T03:00:00+00:00 slot by more than two hours",
        ) in sent
        assert scheduler.BACKUP_JOB not in scheduler.watch(pending, now)  # once per slot

    def test_a_slot_that_ran_or_isnt_two_hours_old_is_not_missed(self, client, sent):  # noqa: ARG002
        pending = scheduler.build()
        started = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
        for job in pending.get_jobs():
            scheduler._seen[job.id] = started
        assert scheduler.BACKUP_JOB not in scheduler.watch(pending, datetime(2026, 12, 15, 4, 30, tzinfo=UTC))
        job_runs.record(scheduler.BACKUP_JOB, status="ok", started_at="2026-12-15T03:00:01.000Z")
        assert scheduler.BACKUP_JOB not in scheduler.watch(pending, datetime(2026, 12, 15, 6, 0, tzinfo=UTC))

    def test_a_slot_before_the_scheduler_started_is_none_of_its_business(self, client, sent):  # noqa: ARG002
        pending = scheduler.build()
        scheduler._seen[scheduler.BACKUP_JOB] = datetime(2026, 12, 15, 4, 0, tzinfo=UTC)
        assert scheduler.BACKUP_JOB not in scheduler.watch(pending, datetime(2026, 12, 15, 9, 0, tzinfo=UTC))


# ---- the fixes -------------------------------------------------------------------------------------


class TestTheTriggers:
    def test_every_trigger_names_its_zone(self):
        jobs = {job.id: job for job in scheduler.build(intake=True).get_jobs()}
        for job_id in ("nightly-backup", "telemetry-archive", "provider-rollup"):
            assert str(jobs[job_id].trigger.timezone) == "UTC"
        for job_id in scheduler.INTAKE_JOBS:
            assert str(jobs[job_id].trigger.timezone) == wera().scheduler.timezone == "Europe/London"
        search = scheduler._search_trigger({"enabled": True, "cron": "0 8 * * 1-5"})
        assert str(search.timezone) == "Europe/London"

    def test_a_zone_that_isnt_one_falls_back(self, monkeypatch):
        monkeypatch.setattr(wera().scheduler, "timezone", "Mars/Olympus")
        assert scheduler.intake_timezone() == "Europe/London"


@pytest.fixture
def daily(monkeypatch):
    monkeypatch.setattr(accounts, "scheduled_for", lambda _account, _key: True)


class TestTheChannels:
    def test_an_account_with_its_inbox_off_is_skipped_not_refused(self, client, daily, monkeypatch):  # noqa: ARG002
        monkeypatch.setattr(intake, "run", lambda *_a: pytest.fail("no run for a channel that is off"))
        from wera_agent.db.models import ProfileRow
        from wera_agent.db.session import owned

        with transaction() as session:
            row = owned(session, ProfileRow)
            row.data = {**row.data, "channels": {**row.data["channels"], "inbox": False}}
        with transaction() as session:
            assert Store(session).enabled_channels(["email_alert", "watchlist"]) == ["watchlist"]
        asyncio.run(job_runs.tracked(scheduler.INBOX_JOB, scheduler._run_channels, ["email_alert"], account=None))
        mine = [r for r in rows(scheduler.INBOX_JOB) if r.account == LOCAL]
        assert [r.status for r in mine] == ["skipped"] and "channel off" in mine[0].detail["reason"]
        job = [r for r in rows(scheduler.INBOX_JOB) if r.account is None][0]
        assert job.status == "ok" and job.detail == {"accountsSkipped": 1}

    def test_an_account_that_started_fresh_and_left_setup_is_skipped_not_failed(self, client, daily, monkeypatch):  # noqa: ARG002
        """20 Dec (Phase 2 review): starting fresh on a new CV deletes the search profile until onboarding
        builds it again; a scheduled search in between is "setup not finished", not a failure to alert on."""
        from sqlalchemy import delete

        from wera_agent.db.models import ProfileRow

        monkeypatch.setattr(intake, "run", lambda *_a: pytest.fail("no run without a profile"))
        with transaction() as session:
            session.execute(delete(ProfileRow))
        asyncio.run(job_runs.tracked(scheduler.INBOX_JOB, scheduler._run_channels, ["email_alert"], account=None))
        mine = [r for r in rows(scheduler.INBOX_JOB) if r.account == LOCAL]
        assert [r.status for r in mine] == ["skipped"] and "setup" in mine[0].detail["reason"]

    def test_a_clash_with_a_running_run_is_retried_once_then_skipped(self, client, daily, monkeypatch):  # noqa: ARG002
        pending = scheduler.build()
        monkeypatch.setattr(scheduler, "_scheduler", pending)
        monkeypatch.setattr(intake, "run", lambda *_a: pytest.fail("no run while one is going"))
        with transaction() as session:
            Store(session).start_runs(["watchlist"], scheduled=True)  # still "running"
        asyncio.run(scheduler._run_channels(["watchlist"], account=LOCAL))
        first = rows(scheduler.WATCHLIST_JOB)[-1]
        assert first.status == "skipped" and first.detail["retryAt"]
        retry = pending.get_job(f"retry:{scheduler.WATCHLIST_JOB}:{LOCAL}")
        assert retry is not None and retry.args[0] == f"{scheduler.WATCHLIST_JOB}:retry"
        # Ten minutes on, the run is still going: skipped, and no third try.
        asyncio.run(retry.func(*retry.args, **retry.kwargs))
        again = rows(f"{scheduler.WATCHLIST_JOB}:retry")
        assert [r.status for r in again] == ["skipped"] and again[0].account == LOCAL
        assert "still going" in again[0].detail["reason"]

    def test_a_failed_account_fails_the_job(self, client, daily, sent, monkeypatch):  # noqa: ARG002
        def boom(*_a):
            raise RuntimeError("feeds down")

        monkeypatch.setattr(intake, "run", boom)
        monkeypatch.setattr(intake, "organisations", list)
        asyncio.run(scheduler._intake(["watchlist"]))
        job = [r for r in rows(scheduler.WATCHLIST_JOB) if r.account is None][0]
        assert job.status == "failed" and "feeds down" in job.error
        assert [r.status for r in rows(scheduler.WATCHLIST_JOB) if r.account == LOCAL] == ["failed"]
        assert len(sent) == 1


class TestTheReconcile:
    def test_it_adds_and_removes_the_harvest_when_the_config_flips(self, monkeypatch):
        pending = scheduler.build()
        assert pending.get_job(scheduler.HARVEST_JOB) is None
        monkeypatch.setattr(wera(), "harvest", HarvestConfig(enabled=True))
        changes = scheduler.reconcile(pending, {})
        assert {scheduler.HARVEST_JOB, scheduler.PREWARM_JOB} <= set(changes["added"])
        assert scheduler.reconcile(pending, {}) == {"added": [], "moved": [], "removed": []}
        monkeypatch.setattr(wera(), "harvest", HarvestConfig(enabled=True, hour=5))
        assert scheduler.reconcile(pending, {})["moved"] == [scheduler.HARVEST_JOB]
        monkeypatch.setattr(wera(), "harvest", HarvestConfig(enabled=False))
        assert set(scheduler.reconcile(pending, {})["removed"]) == {scheduler.HARVEST_JOB, scheduler.PREWARM_JOB}

    def test_and_the_discovery_passes(self, monkeypatch):
        pending = scheduler.build()
        monkeypatch.setattr(wera().discovery.retag, "enabled", True)
        assert scheduler.reconcile(pending, {})["added"] == ["discovery-retag"]


# ---- the per-account inbox -------------------------------------------------------------------------

MAILBOX = "alerts@wera.example"


def alert(to: str, *, header: str = "To") -> bytes:
    return (
        f"From: Job Alerts <alerts@linkedin.com>\n{header}: {to}\nSubject: Your job alert\nMessage-ID: <a@linkedin.com>\n"
        'Content-Type: text/html; charset="utf-8"\n\n<p>hello</p>'
    ).encode()


class FakeImap:
    def __init__(self, messages: dict[int, bytes]):
        self.messages = messages

    def search(self, criteria):
        self.criteria = criteria
        return sorted(self.messages)

    def fetch(self, uids, parts):
        if parts == ["RFC822.SIZE"]:
            return {uid: {b"RFC822.SIZE": len(self.messages[uid])} for uid in uids}
        return {uid: {b"BODY[]": self.messages[uid]} for uid in uids}


@pytest.fixture
def mailbox(monkeypatch):
    from contextlib import contextmanager

    monkeypatch.setenv("ALERTS_IMAP_HOST", "imap.example")
    monkeypatch.setenv("ALERTS_IMAP_USER", MAILBOX)
    monkeypatch.setenv("ALERTS_IMAP_APP_PASSWORD", "pw")
    get_settings.cache_clear()

    def install(messages: dict[int, bytes]) -> FakeImap:
        client = FakeImap(messages)

        @contextmanager
        def opener(host, user, password, folder):
            yield client

        monkeypatch.setattr(inbox, "open_folder", opener)
        return client

    return install


class TestThePlusTag:
    def test_the_tag_comes_from_any_routing_header_of_this_mailbox(self):
        assert inbox.plus_tag(alert("Me <alerts+ab12cd34ef@wera.example>"), MAILBOX) == "ab12cd34ef"
        assert inbox.plus_tag(alert("alerts+AB12CD34EF@WERA.example", header="Delivered-To"), MAILBOX) == "ab12cd34ef"
        assert inbox.plus_tag(alert("alerts@wera.example"), MAILBOX) is None
        # Another mailbox or domain never routes, whatever tag it carries.
        assert inbox.plus_tag(alert("alerts+ab12cd34ef@evil.example"), MAILBOX) is None
        assert inbox.plus_tag(alert("other+ab12cd34ef@wera.example"), MAILBOX) is None
        assert inbox.plus_tag(alert("alerts+x@wera.example"), MAILBOX) is None  # not a tag we make

    def test_each_account_gets_its_own_stored_unguessable_address(self, client, mailbox):  # noqa: ARG002
        from wera_agent.services.accounts import ensure_account

        with transaction("ana") as session:
            ensure_account(session, "ana")
            tag = inbox_routing.tag_for(session)
        with transaction("ana") as session:
            assert inbox_routing.tag_for(session) == tag  # stored, not made again
        with transaction(LOCAL) as session:
            assert inbox_routing.tag_for(session) != tag
        assert len(tag) == 10 and inbox_routing.address_for(tag) == f"alerts+{tag}@wera.example"
        assert inbox_routing.tags_by_account()[tag] == "ana"

    def test_settings_show_the_address_once_there_are_accounts(self, client, api, mailbox):  # noqa: ARG002
        from wera_agent.services.accounts import ensure_account

        assert "address" not in api.ok("GET", "/settings")["inbox"]  # `local` alone: the whole mailbox is theirs
        with transaction("ana") as session:
            ensure_account(session, "ana")
        address = api.ok("GET", "/settings")["inbox"]["address"]
        assert address.startswith("alerts+") and address.endswith("@wera.example")
        assert api.ok("GET", "/settings")["inbox"]["address"] == address


class TestTheRoutedInbox:
    @pytest.fixture
    def two(self, client, daily, mailbox, monkeypatch):  # noqa: ARG002
        from wera_agent.services.accounts import ensure_account

        tags = {}
        for account in (LOCAL, "ana"):
            with transaction(account) as session:
                ensure_account(session, account)
                tags[account] = inbox_routing.tag_for(session)
        monkeypatch.setattr(Store, "enabled_channels", lambda self, channels: list(channels))
        got: dict[str, list[int]] = {}

        def run(channels, ids):
            from wera_agent.tenancy import current_user

            got[current_user()] = [uid for uid, _raw in intake.PREFETCHED.get()]

        monkeypatch.setattr(intake, "run", run)
        return tags, got

    def test_the_mailbox_is_read_once_and_each_message_goes_to_its_account(self, two, mailbox):
        tags, got = two
        client = mailbox(
            {
                11: alert(f"alerts+{tags['ana']}@wera.example"),
                12: alert(f"alerts+{tags[LOCAL]}@wera.example", header="Delivered-To"),
                13: alert("alerts@wera.example"),  # untagged
                14: alert("alerts+zz99zz99zz@wera.example"),  # nobody's tag
                15: alert(f"alerts+{tags['ana']}@wera.example"),
            }
        )
        asyncio.run(scheduler._intake(["email_alert"]))
        assert got == {"ana": [11, 15], LOCAL: [12]}
        job = [r for r in rows(scheduler.INBOX_JOB) if r.account is None][0]
        assert job.status == "ok"
        expected = {"checked": 5, "routed": 3, "accounts": 2, "untagged": 1, "unknownTag": 1, "accountsOk": 2}
        assert {key: job.detail.get(key) for key in expected} == expected
        assert {r.account for r in rows(scheduler.INBOX_JOB) if r.account} == {"ana", LOCAL}
        assert inbox_routing.last_uid() == 15
        # The next slot asks only for what is newer.
        asyncio.run(scheduler._intake(["email_alert"]))
        assert client.criteria == ["UID", "16:*"]

    def test_a_check_now_reads_only_its_own_tag(self, two, mailbox, monkeypatch):
        tags, _got = two
        mailbox({21: alert(f"alerts+{tags['ana']}@wera.example"), 22: alert("alerts@wera.example")})
        seen: list[int] = []
        real = inbox.read_all

        def spy(messages, senders, **kwargs):
            seen.extend(uid for uid, _raw in messages)
            return real(messages, senders, **kwargs)

        monkeypatch.setattr(inbox, "read_all", spy)
        result = inbox.check(
            host="h",
            user=MAILBOX,
            password="p",
            folder="f",
            senders=[],
            last_uid=None,
            now=datetime.now(UTC),
            only_tag=tags["ana"],
        )
        assert seen == [21] and result.last_uid == 22 and result.checked == 2

    def test_a_self_hosted_mailbox_keeps_the_old_read(self, client, daily, mailbox, monkeypatch):  # noqa: ARG002
        ran: list[str] = []

        async def old(channels, **kwargs):
            ran.append(kwargs.get("job"))

        monkeypatch.setattr(scheduler, "_run_channels", old)
        monkeypatch.setattr(inbox_routing, "collect", lambda: pytest.fail("a single mailbox is read per account"))
        asyncio.run(scheduler._intake(["email_alert"]))
        assert ran == [scheduler.INBOX_JOB]


# ---- /healthz?deep=1 -------------------------------------------------------------------------------


class TestTheDeepHealth:
    def test_plain_healthz_is_unchanged(self, client):
        body = client.get("/healthz").json()
        assert body["ok"] is True and "checks" not in body

    def test_deep_checks_the_database_and_in_demo_nothing_else(self, client):
        body = client.get("/healthz?deep=1").json()
        assert body["ok"] is True and body["checks"]["db"] == {"ok": True}

    def test_deep_fails_without_redis_or_a_heartbeat(self, client, monkeypatch):
        monkeypatch.setenv("WERA_DEMO_MODE", "false")
        get_settings.cache_clear()
        response = client.get("/healthz?deep=1")
        assert response.status_code == 503
        checks = response.json()["checks"]
        assert checks["redis"] == {"ok": False} and checks["scheduler"]["ok"] is False

    def test_a_fresh_heartbeat_is_healthy(self, client, redis, monkeypatch):
        monkeypatch.setenv("WERA_DEMO_MODE", "false")
        get_settings.cache_clear()
        monkeypatch.setattr(job_runs, "_redis", lambda: redis)
        job_runs.beat()
        response = client.get("/healthz?deep=1")
        assert response.status_code == 200, response.text
        assert response.json()["checks"]["scheduler"]["heartbeatAgeSeconds"] == 0


class TestTheRoutedRead:
    def test_routed_mail_is_read_without_opening_the_mailbox(self, client, monkeypatch):  # noqa: ARG002
        from types import SimpleNamespace

        from tests.test_inbox import LINKEDIN_HTML, message
        from wera_agent.clock import now_ms

        monkeypatch.setattr(inbox, "dkim_aligned", lambda raw, domain: True)
        monkeypatch.setattr(inbox, "open_folder", lambda *_a: pytest.fail("the scheduler already read the mailbox"))
        monkeypatch.setattr(intake.resolve, "resolve", lambda **_k: SimpleNamespace(url=None, ats=None))
        raw = message(sender="linkedin.com", html=LINKEDIN_HTML, dkim_domain="linkedin.com")
        token = intake.PREFETCHED.set([(7, raw)])
        try:
            with transaction() as session:
                out = intake.from_inbox(session, Store(session).get_profile(), None, now_ms())
        finally:
            intake.PREFETCHED.reset(token)
        assert [job.title for job in out.jobs] == ["Graduate ML Engineer", "Junior Backend Developer"]
        assert out.emails == 1 and out.last_uid is None and not out.errors

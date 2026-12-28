"""M34 (9 Dec): the matcher's work queue, its worker, the scheduler's hand-over, and migration 0030.

Accounts are claimed when due (or behind the corpus and rested), the morning's first, each leased to one
worker; the release sets the next pass. `SKIP LOCKED` is Postgres-only, so its test runs only in the
Postgres lane.
"""

import asyncio
import os

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

from wera_agent import clock
from wera_agent.clock import iso
from wera_agent.config import MatcherConfig
from wera_agent.db.models import IntakeRunRow, JobRow, MatchQueueRow
from wera_agent.db.session import engine, transaction
from wera_agent.graphs import intake
from wera_agent.match import queue
from wera_agent.match import run as matching
from wera_agent.match.percolate import Mark
from wera_agent.match.worker import Worker
from wera_agent.migrate import _config, upgrade
from wera_agent.services import accounts
from wera_agent.services.store import Store
from wera_agent.tenancy import LOCAL

from .matcher_corpus import HOUR, posting, store

needs_postgres = pytest.mark.skipif(
    not os.environ.get("WERA_TEST_DATABASE_URL"), reason="needs WERA_TEST_DATABASE_URL (the Postgres lane)"
)
MINUTE = 60_000
CONFIG = MatcherConfig(every_hours=3, retry_minutes=5, new_postings_minutes=30, lease_seconds=900)


def half() -> float:
    return 0.5  # no jitter


def row(account: str) -> MatchQueueRow:
    with transaction() as session:
        return session.get(MatchQueueRow, account)


class TestClaim:
    def test_due_accounts_come_the_mornings_first_and_are_leased(self, migrated):
        now = clock.now_ms()
        with transaction() as session:
            queue.enqueue(session, ["quiet"], now_ms=now - 10 * MINUTE, scheduled=False)
            queue.enqueue(session, ["morning"], now_ms=now, scheduled=True)
            queue.ensure(session, "later", now_ms=now, due_ms=now + HOUR)
        with transaction() as session:
            claimed = queue.claim(session, now_ms=now, limit=10, config=CONFIG)
        assert [(c.account, c.scheduled) for c in claimed] == [("morning", True), ("quiet", False)]
        assert row("morning").lease_until == iso(now + 900_000) and row("later").lease_until is None

    def test_a_leased_account_isnt_claimed_again_until_its_lease_runs_out(self, migrated):
        now = clock.now_ms()
        with transaction() as session:
            queue.enqueue(session, ["a"], now_ms=now)
        with transaction() as session:
            assert len(queue.claim(session, now_ms=now, limit=5, config=CONFIG)) == 1
        with transaction() as session:
            assert queue.claim(session, now_ms=now, limit=5, config=CONFIG) == []
        with transaction() as session:
            assert [c.account for c in queue.claim(session, now_ms=now + 901_000, limit=5, config=CONFIG)] == ["a"]

    def test_an_account_behind_the_corpus_is_due_once_it_has_rested(self, migrated):
        now = clock.now_ms()
        store([posting("Software Engineer", job_id="p1")], at=now - HOUR)
        with transaction() as session:
            queue.ensure(session, "behind", now_ms=now, due_ms=now + 2 * HOUR)
            queue.advance(session, "behind", Mark(iso(now - 2 * HOUR), 1), now_ms=now - 10 * MINUTE, every_hours=3)
        with transaction() as session:
            assert queue.claim(session, now_ms=now, limit=5, config=CONFIG) == []  # matched 10 minutes ago
        with transaction() as session:
            assert [c.account for c in queue.claim(session, now_ms=now + 25 * MINUTE, limit=5, config=CONFIG)] == ["behind"]

    def test_an_account_level_with_the_corpus_waits_for_its_time(self, migrated):
        now = clock.now_ms()
        store([posting("Software Engineer", job_id="p1")], at=now - HOUR)
        with transaction() as session:
            queue.ensure(session, "level", now_ms=now, due_ms=now + 2 * HOUR)
            queue.advance(session, "level", Mark(iso(now - HOUR), 10**9), now_ms=now - 2 * HOUR, every_hours=3)
        with transaction() as session:
            assert queue.claim(session, now_ms=now, limit=5, config=CONFIG) == []


class TestRelease:
    def claimed(self, now: int, *, scheduled: bool = True) -> queue.Claim:
        with transaction() as session:
            queue.enqueue(session, ["a"], now_ms=now, scheduled=scheduled)
        with transaction() as session:
            return queue.claim(session, now_ms=now, limit=1, config=CONFIG)[0]

    def test_a_pass_comes_round_again_in_every_hours(self, migrated):
        now = clock.now_ms()
        claim = self.claimed(now)
        with transaction() as session:
            due = queue.release(session, claim, now_ms=now, outcome=queue.DONE, config=CONFIG, rand=half)
        got = row("a")
        assert due == iso(now + 3 * HOUR) and got.lease_until is None and not got.scheduled
        assert got.matched_at == iso(now) and got.attempts == 0

    def test_a_failure_backs_off_doubling_up_to_every_hours(self, migrated):
        now = clock.now_ms()
        waits = []
        for _ in range(8):
            claim = self.claimed(now)
            with transaction() as session:
                due = queue.release(session, claim, now_ms=now, outcome=queue.FAILED, config=CONFIG, error="boom", rand=half)
            waits.append((clock.parse_ms(due) - now) // MINUTE)
        assert waits == [5, 10, 20, 40, 80, 160, 180, 180]
        got = row("a")
        assert got.attempts == 8 and got.last_error == "boom" and got.scheduled  # the morning's pass is still owed

    def test_a_busy_account_comes_round_in_minutes_and_keeps_its_place(self, migrated):
        now = clock.now_ms()
        claim = self.claimed(now)
        with transaction() as session:
            due = queue.release(session, claim, now_ms=now, outcome=queue.BUSY, config=CONFIG, rand=half)
        assert due == iso(now + 5 * MINUTE) and row("a").scheduled and row("a").attempts == 0

    def test_an_unknown_outcome_is_refused(self, migrated):
        claim = self.claimed(clock.now_ms())
        with transaction() as session, pytest.raises(ValueError):
            queue.release(session, claim, now_ms=clock.now_ms(), outcome="maybe", config=CONFIG)


class TestTheWatermark:
    def test_it_never_goes_back_and_a_reset_forgets_it(self, migrated):
        now = clock.now_ms()
        with transaction() as session:
            queue.advance(session, "a", Mark("2026-12-01T00:00:00.000Z", 5), now_ms=now, every_hours=3)
            queue.advance(session, "a", Mark("2026-11-01T00:00:00.000Z", 9), now_ms=now, every_hours=3)
            queue.advance(session, "a", None, now_ms=now, every_hours=3)
            assert queue.watermark(session, "a") == Mark("2026-12-01T00:00:00.000Z", 5)
            queue.reset(session, "a")
            assert queue.watermark(session, "a") is None


@pytest.fixture
def scheduled(monkeypatch):
    monkeypatch.setattr(accounts, "scheduled_for", lambda _account, _key: True)
    monkeypatch.setattr(intake, "organisations", list)


@pytest.fixture
def corpus(client):
    with transaction() as session:
        matching.set_mode(session, matching.CORPUS)
    store([posting("Graduate Software Engineer", token="corpusco", job_id="kept-1")])


def runs(channel: str = "watchlist") -> list[IntakeRunRow]:
    with transaction() as session:
        return list(session.scalars(select(IntakeRunRow).where(IntakeRunRow.channel == channel)).all())


def matched() -> int:
    with transaction() as session:
        return len(session.scalars(select(JobRow.id).where(JobRow.posting_id.is_not(None))).all())


class TestTheWorker:
    def test_the_mornings_pass_is_a_watchlist_run(self, corpus, scheduled):
        before = len(runs())
        with transaction() as session:
            queue.enqueue(session, [LOCAL], now_ms=clock.now_ms(), scheduled=True)
        tally = Worker().run_once()
        assert tally.outcomes == {queue.DONE: 1}
        assert len(runs()) == before + 1 and runs()[-1].status == "succeeded"
        assert matched() == 1 and row(LOCAL).watermark_at is not None and not row(LOCAL).scheduled

    def test_a_pass_between_is_quiet(self, corpus, scheduled):
        before = len(runs())
        with transaction() as session:
            queue.enqueue(session, [LOCAL], now_ms=clock.now_ms(), scheduled=False)
        assert Worker().run_once().outcomes == {queue.DONE: 1}
        assert len(runs()) == before and matched() == 1

    def test_an_account_not_in_corpus_mode_is_skipped(self, client, scheduled):
        store([posting("Graduate Software Engineer", token="corpusco", job_id="kept-1")])
        with transaction() as session:
            queue.enqueue(session, [LOCAL], now_ms=clock.now_ms(), scheduled=True)
        assert Worker().run_once().outcomes == {queue.SKIPPED: 1}
        assert matched() == 0 and row(LOCAL).watermark_at is None

    def test_an_account_whose_own_run_is_going_comes_round_again_soon(self, corpus, scheduled):
        with transaction() as session:
            Store(session).start_runs(["board_search"], scheduled=True)
            queue.enqueue(session, [LOCAL], now_ms=clock.now_ms(), scheduled=True)
        assert Worker().run_once().outcomes == {queue.BUSY: 1}
        assert row(LOCAL).scheduled and matched() == 0

    def test_a_failed_pass_is_recorded_and_retried(self, corpus, scheduled, monkeypatch):
        def broken(*_a, **_k):
            raise RuntimeError("no")

        monkeypatch.setattr(matching, "run_account", broken)
        with transaction() as session:
            queue.enqueue(session, [LOCAL], now_ms=clock.now_ms(), scheduled=False)
        tally = Worker().run_once()
        assert tally.outcomes == {queue.FAILED: 1} and tally.errors == ["RuntimeError"]
        assert row(LOCAL).attempts == 1 and row(LOCAL).last_error == "RuntimeError"


@pytest.fixture
def matcher_running(monkeypatch):
    """`WERA_MATCHER=1`: the container runs `wera worker` (scripts/container-start.sh)."""
    from wera_agent.settings import get_settings

    monkeypatch.setenv("WERA_MATCHER", "1")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


class TestTheScheduler:
    def test_without_a_matcher_worker_the_morning_runs_a_corpus_account_here(self, corpus, scheduled, monkeypatch):
        """21 Dec (corpus for every account): `pnpm dev`, which the ngrok beta runs on, starts no `wera
        worker`. A queued morning pass would never run, so the scheduler runs it itself — in corpus mode,
        a read of the shared postings (`intake._from_corpus`), not a fetch of every board."""
        from wera_agent.api import scheduler

        monkeypatch.delenv("WERA_MATCHER", raising=False)
        ran = []
        monkeypatch.setattr(intake, "run", lambda channels, ids: ran.append(channels))
        asyncio.run(scheduler._run_channels(["watchlist"], account=LOCAL))
        assert ran == [["watchlist"]] and row(LOCAL) is None

    def test_the_morning_queues_a_corpus_account_instead_of_running_it(self, corpus, scheduled, matcher_running, monkeypatch):  # noqa: ARG002
        from wera_agent.api import scheduler

        def no_run(*_a, **_k):
            raise AssertionError("the worker runs this account's pass")

        monkeypatch.setattr(intake, "run", no_run)
        asyncio.run(scheduler._run_channels(["watchlist"], account=LOCAL))
        got = row(LOCAL)
        assert got is not None and got.scheduled and got.due_at <= iso(clock.now_ms())

    def test_a_legacy_account_is_run_there_as_before(self, client, scheduled, monkeypatch):
        from wera_agent.api import scheduler

        ran = []
        monkeypatch.setattr(intake, "run", lambda channels, ids: ran.append((channels, sorted(ids))))
        asyncio.run(scheduler._run_channels(["watchlist"], account=LOCAL))
        assert ran == [(["watchlist"], ["watchlist"])] and row(LOCAL) is None

    def test_other_channels_are_never_queued(self, corpus, scheduled, monkeypatch):
        from wera_agent.api import scheduler

        ran = []
        monkeypatch.setattr(intake, "run", lambda channels, ids: ran.append(channels))
        asyncio.run(scheduler._run_channels(["email_alert"], account=LOCAL))
        assert ran == [["email_alert"]] and row(LOCAL) is None


class TestTheMigration:
    def test_it_adds_the_queue_and_the_column_and_takes_them_away_again(self, tmp_path):
        from alembic import command

        url = f"sqlite:///{tmp_path / 'm.db'}"
        upgrade(url)
        eng = create_engine(url)
        try:
            found = inspect(eng)
            assert "posting_id" in {c["name"] for c in found.get_columns("jobs")}
            assert "ix_jobs_posting_id" in {i["name"] for i in found.get_indexes("jobs")}
            assert {"account", "due_at", "lease_until", "attempts", "watermark_at", "watermark_id"} <= {
                c["name"] for c in found.get_columns("match_queue")
            }
            # A job with a score, to see the downgrade's table rebuild doesn't cascade into the score.
            with eng.begin() as conn:
                conn.execute(
                    text(
                        "insert into jobs (user_id, id, dedupe_key, status, title, company, first_seen, data, questions, posting_id)"
                        " values ('local', 'j1', 'k1', 'new', 'T', 'C', '2026-12-01', '{}', '[]', 7)"
                    )
                )
                conn.execute(
                    text(
                        "insert into fit_reports (user_id, job_id, evidence, model, created_at)"
                        " values ('local', 'j1', '{}', 'm', '2026-12-01')"
                    )
                )
            command.downgrade(_config(url), "0029")
            found = inspect(eng)
            assert "match_queue" not in found.get_table_names()
            assert "posting_id" not in {c["name"] for c in found.get_columns("jobs")}
            assert {i["name"] for i in found.get_indexes("jobs")} >= {"ix_jobs_hidden_near", "ix_jobs_user_status_seen"}
            with eng.connect() as conn:
                assert conn.execute(text("select count(*) from fit_reports")).scalar() == 1
            command.upgrade(_config(url), "head")
            assert "match_queue" in inspect(eng).get_table_names()
        finally:
            eng.dispose()


@needs_postgres
def test_two_workers_claiming_at_once_get_different_accounts(migrated):
    """`FOR UPDATE SKIP LOCKED`: the second worker skips the accounts the first holds, rather than waiting
    for them or taking them too."""
    now = clock.now_ms()
    with transaction() as session:
        queue.enqueue(session, [f"account{n}" for n in range(4)], now_ms=now)
    with Session(engine()) as first, Session(engine()) as second:
        held = queue.claim(first, now_ms=now, limit=2, config=CONFIG)  # uncommitted: its rows stay locked
        second.execute(text("SET LOCAL lock_timeout = '2s'"))
        other = queue.claim(second, now_ms=now, limit=4, config=CONFIG)
        assert len(held) == 2 and len(other) == 2
        assert {c.account for c in held}.isdisjoint({c.account for c in other})
        first.commit()
        second.commit()

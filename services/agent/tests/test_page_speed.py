"""21 Dec (page speed): the Jobs screen's reads in fewer round trips, answering exactly as before.

Measured on the beta setup (agent on a laptop, Supabase in eu-west-1, ~37 ms a round trip):
`shortlist_meta` ran 23 statements and `nav_counts` 4, and every score's validity was decided by
re-running the keyword filter over the post. See docs/superpowers/plans/2026-12-21-page-speed.md.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, select

from wera_agent.db.session import engine, transaction
from wera_agent.nodes import fit
from wera_agent.services.store import Store

GOLDEN = Path(__file__).parent / "fixtures" / "page_speed_meta.json"


@pytest.fixture
def live(client, monkeypatch):  # noqa: ARG001
    """Counted as a live account runs: the demo animates its runs on every read, which no live read does."""
    from wera_agent.settings import get_settings

    monkeypatch.setenv("WERA_DEMO_MODE", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def statements(fn: Callable[[Store], Any]) -> tuple[Any, list[str]]:
    """What `fn` returns, and the SQL statements it ran, in order."""
    ran: list[str] = []

    def count(_conn, _cur, statement, *_args) -> None:
        ran.append(statement)

    event.listen(engine(), "before_cursor_execute", count)
    try:
        with transaction() as session:
            result = fn(Store(session))
    finally:
        event.remove(engine(), "before_cursor_execute", count)
    return result, ran


def meta_json(store: Store) -> dict:
    """The meta without its clock: every count and switch, and which jobs each list holds, in order.
    The demo seed's times move with the clock, so a whole-document copy can't be golden."""
    meta = json.loads(store.shortlist_meta().model_dump_json(by_alias=True))
    out: dict = {}
    for key, value in meta.items():
        if isinstance(value, list) and value and isinstance(value[0], dict) and "id" in value[0]:
            out[key] = [(j["id"], j["status"], j.get("hiddenReason"), j.get("outsidePlaces")) for j in value]
        elif key == "channels":
            out[key] = [(c["channel"], c["enabled"], c["detail"]) for c in value]
        else:
            out[key] = value
    return json.loads(json.dumps(out))


class TestShortlistMeta:
    def test_answers_as_before(self, store):
        """The golden copy was taken from the code before this change, on the demo seed."""
        if not GOLDEN.exists():  # pragma: no cover — written once, from the old code
            GOLDEN.write_text(json.dumps(meta_json(store), indent=1, sort_keys=True))
            pytest.skip("golden written")
        assert meta_json(store) == json.loads(GOLDEN.read_text())

    def test_runs_at_most_14_statements(self, live):  # noqa: ARG002
        statements(lambda s: s.shortlist_meta())  # the first read settles
        _, ran = statements(lambda s: s.shortlist_meta())
        assert len(ran) <= 14, ran


class TestScoreValidity:
    def cases(self, store) -> list[tuple[Any, dict]]:
        from wera_agent.db.models import FitReportRow
        from wera_agent.db.session import owned

        version, model, fingerprint = store.cv().version, store.scoring_model(), store.cv_fingerprint()
        jobs = store.list_jobs("new")[:4]
        assert len(jobs) == 4
        current = {"cv_version": version, "model": model, "cv_hash": fingerprint}
        # An old CV, another model, a changed post, an old rubric, and no score at all.
        owned(store.s, FitReportRow, jobs[1].id).job_hash = "changed"
        row = owned(store.s, FitReportRow, jobs[2].id)
        row.evidence = {**row.evidence, "rubric": "old"}
        store.s.delete(owned(store.s, FitReportRow, jobs[3].id))
        store.s.flush()
        return [
            (jobs[0], current),
            (jobs[0], {**current, "cv_version": version + 1, "cv_hash": "another"}),
            (jobs[0], {**current, "model": "not-a-model"}),
            (jobs[1], current),
            (jobs[2], current),
            (jobs[3], current),
        ]

    def test_agrees_with_cached_evidence(self, store):
        answers = []
        for job, kwargs in self.cases(store):
            expected = fit.cached_evidence(store.s, job, **kwargs) is not None
            assert fit.score_is_current(store.s, job, **kwargs) == expected
            answers.append(expected)
        assert True in answers and False in answers

    def test_jobs_needing_score_never_runs_the_keyword_filter(self, store, monkeypatch):
        monkeypatch.setattr(fit, "with_posted_keywords", lambda *_: pytest.fail("validity is a yes or no"))
        store.jobs_needing_score(cv_version=store.cv().version, model=store.scoring_model())


class TestTheCountsAreTheAccountsOwn:
    def test_another_accounts_jobs_are_not_counted(self, client):  # noqa: ARG002
        """Ana holds a copy of every one of the local account's jobs; the local counts don't move."""
        from wera_agent.db.models import FitReportRow, JobRow
        from wera_agent.services.accounts import ensure_account

        before, _ = statements(lambda s: s.shortlist_meta())
        def copy(rows: list) -> list[dict]:
            return [{c.key: getattr(r, c.key) for c in r.__table__.columns if c.key != "user_id"} for r in rows]

        with transaction() as session:
            jobs, fits = copy(session.query(JobRow).all()), copy(session.query(FitReportRow).all())
        with transaction() as session:
            ensure_account(session, "ana")
        with transaction("ana") as session:
            session.add_all(JobRow(**j) for j in jobs)
            session.flush()
            session.add_all(FitReportRow(**f) for f in fits[: len(fits) // 2])
        after, _ = statements(lambda s: s.shortlist_meta())
        for field in ("hidden_total", "near_misses", "awaiting_score", "snoozed", "rejected", "stale_scores"):
            assert getattr(after, field) == getattr(before, field), field


class TestNav:
    def test_is_one_statement_once_settled(self, live):  # noqa: ARG002
        statements(lambda s: s.nav_counts())  # the first read settles
        _, ran = statements(lambda s: s.nav_counts())
        assert len(ran) == 1, ran

    def test_a_snoozed_job_still_wakes_within_a_minute(self, store):
        from wera_agent.db.models import JobRow
        from wera_agent.services.store import SETTLE_EVERY_MS
        from wera_agent.sources.normalise import iso

        now = store.now
        row = store.s.query(JobRow).filter(JobRow.status == "new").first()
        row.status, row.snoozed_until = "snoozed", iso(now + 30_000)
        row.data = {**row.data, "status": "snoozed", "snoozedUntil": row.snoozed_until}
        store.s.flush()
        Store(store.s, now=now).nav_counts()
        Store(store.s, now=now + 31_000).nav_counts()  # due, but settled 31 s ago
        assert row.status == "snoozed"
        Store(store.s, now=now + SETTLE_EVERY_MS + 1).nav_counts()
        assert row.status == "new"

    def test_counts_are_the_accounts_own(self, client):  # noqa: ARG002
        from wera_agent.db.models import JobRow
        from wera_agent.services.accounts import ensure_account

        before, _ = statements(lambda s: s.nav_counts())
        with transaction() as session:
            jobs = [{c.key: getattr(r, c.key) for c in r.__table__.columns if c.key != "user_id"} for r in session.query(JobRow).all()]
            ensure_account(session, "ana")
        with transaction("ana") as session:
            session.add_all(JobRow(**j) for j in jobs)
        after, _ = statements(lambda s: s.nav_counts())
        assert (after.jobs, after.review) == (before.jobs, before.review)


class TestConnections:
    """21 Dec (page speed): a page's 8 calls share kept connections rather than opening throwaway ones
    (240–390 ms each to the pooler), and a connection in use is not pinged before every request."""

    class Pinger:
        def __init__(self, *, dead: bool = False) -> None:
            self.dead, self.pings = dead, 0

        def __call__(self, _dbapi_conn) -> None:
            self.pings += 1
            if self.dead:
                raise OSError("server closed the connection")

    class Record:
        def __init__(self, idle_for: float, now: float) -> None:
            self.info = {"checked_in": now - idle_for}

    def test_a_connection_used_within_30_s_is_not_pinged(self):
        from wera_agent.db.session import ping_if_idle

        ping = self.Pinger()
        ping_if_idle(object(), self.Record(idle_for=5, now=100.0), idle_s=30, now=100.0, ping=ping)
        assert ping.pings == 0

    def test_an_idle_connection_is_pinged(self):
        from wera_agent.db.session import ping_if_idle

        ping = self.Pinger()
        ping_if_idle(object(), self.Record(idle_for=31, now=100.0), idle_s=30, now=100.0, ping=ping)
        assert ping.pings == 1

    def test_a_dead_idle_connection_is_replaced_not_used(self):
        from sqlalchemy.exc import DisconnectionError

        from wera_agent.db.session import ping_if_idle

        with pytest.raises(DisconnectionError):  # the pool's cue to connect afresh and retry
            ping_if_idle(object(), self.Record(idle_for=31, now=100.0), idle_s=30, now=100.0, ping=self.Pinger(dead=True))

    def test_idle_time_counts_a_laptop_sleep(self):
        """I4: `time.monotonic()` stops while a Mac sleeps, so a connection the pooler dropped during a
        two-hour sleep measured as seconds idle and wasn't pinged. Idle time is wall-clock time."""
        import time

        from wera_agent.db import session

        assert session.idle_clock is time.time

    def test_a_clock_that_went_backwards_counts_as_idle(self):
        from wera_agent.db.session import ping_if_idle

        ping = self.Pinger()
        ping_if_idle(object(), self.Record(idle_for=-120, now=100.0), idle_s=30, now=100.0, ping=ping)
        assert ping.pings == 1

    def test_postgres_keeps_7_connections_without_a_ping_per_checkout(self, monkeypatch):
        from wera_agent.db.session import make_engine
        from wera_agent.settings import get_settings

        get_settings.cache_clear()
        eng = make_engine("postgresql://u:p@localhost:5999/x")
        # I2 (21 Dec review): 7 + 2 here, 2 + 1 the scheduler, 1 + 1 the crawler: 14 of the pooler's 15,
        # leaving one for a pack draft's checkpointer.
        assert eng.pool.size() == 7 and eng.pool._max_overflow == 2
        assert not eng.pool._pre_ping

    @pytest.mark.parametrize(("command", "size", "overflow"), [("scheduler", 2, 1), ("crawler", 1, 1), ("worker", 2, 1)])
    def test_background_processes_keep_few_connections_and_wait_for_them(self, monkeypatch, command, size, overflow):
        """The pooler takes 15 clients in all. I3 (21 Dec review): the scheduler scores on 6 threads and the
        crawler fetches on 8, more than their connections; past the 30 s default wait a thread failed. A
        background process waits five minutes for a connection instead."""
        from wera_agent import cli
        from wera_agent.settings import get_settings

        for name in ("DB_POOL_SIZE", "DB_MAX_OVERFLOW", "DB_POOL_TIMEOUT"):
            monkeypatch.delenv(name, raising=False)
        cli.small_pool(command)
        s = get_settings()
        assert (s.db_pool_size, s.db_max_overflow, s.db_pool_timeout) == (size, overflow, 300)

    def test_the_pool_wait_reaches_the_engine(self, monkeypatch):
        from wera_agent.db.session import make_engine
        from wera_agent.settings import get_settings

        monkeypatch.setenv("DB_POOL_TIMEOUT", "300")
        get_settings.cache_clear()
        assert make_engine("postgresql://u:p@localhost:5999/x").pool._timeout == 300


class TestTheRateLimitCheck:
    def test_does_not_hold_up_other_requests(self, client, monkeypatch):  # noqa: ARG002
        """A blocking Redis call in the async middleware froze every request behind it: a page's 8
        calls queued for each other's check. Two checks of 0.3 s now overlap."""
        import asyncio
        import time

        import httpx

        from tests.conftest import TOKEN
        from wera_agent import ratelimit
        from wera_agent.main import create_app

        monkeypatch.setattr(ratelimit, "check", lambda _account: time.sleep(0.3))
        app = create_app(manage_database=False)

        async def both() -> float:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://agent") as c:
                started = time.perf_counter()
                await asyncio.gather(*(c.get("/nav", headers={"authorization": f"Bearer {TOKEN}"}) for _ in range(2)))
                return time.perf_counter() - started

        assert asyncio.run(both()) < 0.55


class TestBriefJobs:
    """21 Dec (page speed): the Jobs list carried every post in full, twice over (`descriptionMd` and its
    laid-out `descriptionView`): 330 of 489 KB, for text shown only when a card is opened."""

    def test_a_brief_list_carries_no_full_posts(self, api):
        from wera_agent.services.store import BRIEF_CHARS

        items = api.ok("GET", "/jobs?brief=1")["items"]
        assert items
        assert all(j.get("descriptionView") is None for j in items)
        assert all(len(j["descriptionMd"] or "") <= BRIEF_CHARS + 1 for j in items)  # + the ellipsis
        assert any(j["descriptionClipped"] for j in items)

    def test_a_job_without_a_post_stays_unclipped(self, store):
        from wera_agent.services.store import brief_job

        job = store.list_jobs("new")[0].model_copy(update={"description_md": None, "description_view": None})
        assert brief_job(job).description_clipped is False and brief_job(job).description_md is None

    def test_a_short_post_is_kept_whole(self, store):
        from wera_agent.services.store import brief_job

        job = store.list_jobs("new")[0].model_copy(update={"description_md": "Python and SQL."})
        out = brief_job(job)
        assert out.description_md == "Python and SQL." and out.description_view is None
        assert out.description_clipped is True  # the laid-out view went, so the card still asks for the job

    def test_without_brief_the_list_is_unchanged(self, api):
        full = api.ok("GET", "/jobs")["items"]
        assert all(not j["descriptionClipped"] for j in full)
        assert any(j.get("descriptionView") for j in full)

    def test_one_job_comes_with_its_whole_post(self, api):
        job_id = api.ok("GET", "/jobs?brief=1")["items"][0]["id"]
        one = api.ok("GET", f"/jobs/{job_id}")
        assert not one["descriptionClipped"] and one.get("descriptionView")

    def test_the_meta_lists_are_brief(self, api):
        meta = api.ok("GET", "/jobs/meta")
        for job in [*meta["hidden"], *meta["awaiting"], *meta["previews"]]:
            assert job.get("descriptionView") is None


class TestThePostIsNormalisedOnce:
    def test_checking_many_terms_against_one_post_normalises_the_post_once(self):
        """21 Dec (page speed): `text_has_term` re-spelled the whole post for every term it was asked —
        ~2,500 passes over the posts on one Jobs list read, a fifth of a second."""
        from wera_agent.domain import vocab

        vocab.haystack.cache_clear()
        post = "We use Python, SQL and the behaviour of colour models. " * 40
        for term in ("python", "sql", "behaviour", "color", "rust", "excel"):
            vocab.text_has_term(post, term)
        info = vocab.haystack.cache_info()
        assert (info.misses, info.hits) == (1, 5)


class TestFinalReviewFixes:
    def test_the_hidden_sample_reads_near_misses_by_their_index(self, live):  # noqa: ARG002
        """I1: one query sorted by a CASE over the near-miss JSON made Postgres read every hidden job
        (~3,000 on a real account) instead of the partial index `ix_jobs_hidden_near`."""
        _, ran = statements(lambda s: s.hidden_sample(limit=50))
        assert not any("CASE" in st.upper() for st in ran), ran

    def test_the_meta_agrees_with_the_old_queries_on_a_busy_account(self, store):
        """I5: the demo seed has no near misses, no unscored and no stale jobs. Here: 60 near misses (more
        than the 50 shown), 5 other hidden, 4 new jobs with no score and 2 with a score from another CV."""
        from wera_agent.db.models import FitReportRow, JobRow
        from wera_agent.db.session import owned
        from wera_agent.domain.filters import NEAR_MISS

        hidden = store.s.query(JobRow).filter(JobRow.status == "hidden").first()
        template = {c.key: getattr(hidden, c.key) for c in hidden.__table__.columns if c.key not in ("user_id",)}
        for i in range(65):
            reason = f"{NEAR_MISS}: Analyst {i}" if i < 60 else "Outside your places"
            data = {**template["data"], "id": f"busy-{i}", "dedupeKey": f"busy:{i}", "hiddenReason": reason}
            store.s.add(JobRow(**{**template, "id": f"busy-{i}", "dedupe_key": f"busy:{i}", "data": data, "first_seen": f"2026-12-{10 + i % 9:02d}T{i % 24:02d}:00:00.000Z"}))
        new = store.list_jobs("new")
        for job in new[:4]:
            store.s.delete(owned(store.s, FitReportRow, job.id))
        for job in new[4:6]:
            owned(store.s, FitReportRow, job.id).cv_version, owned(store.s, FitReportRow, job.id).cv_hash = -1, "another"
        store.s.flush()

        meta = store.shortlist_meta()
        old_near = store.s.scalars(
            select(JobRow).where(JobRow.status == "hidden", store._near_miss_clause()).order_by(JobRow.first_seen.desc()).limit(50)
        ).all()
        assert [j.id for j in meta.hidden] == [r.id for r in old_near]
        assert meta.near_misses == store.count_near_misses() == 60
        assert meta.hidden_total == store.count_jobs("hidden")
        assert meta.awaiting_score == store.awaiting_score() == 4
        assert [j.id for j in meta.awaiting] == [j.id for j in store.list_awaiting_score(limit=store.HIDDEN_SHOWN)]
        assert meta.stale_scores == store.stale_on_board() == 2


class TestTheShortlistHead:
    """21 Dec (page speed, next step): the Jobs list waited on the whole meta (~1.1 s on the beta). The
    page now waits only for what it needs above the list — the running searches and the channels — and
    the rest of the meta streams in behind."""

    def test_says_what_the_meta_says(self, api):
        head, meta = api.ok("GET", "/jobs/meta/head"), api.ok("GET", "/jobs/meta")
        assert head == {"activeRunIds": meta["activeRunIds"], "channels": meta["channels"]}

    def test_is_three_statements(self, live):  # noqa: ARG002
        statements(lambda s: s.shortlist_head())  # settled by the first read, as the page's other calls do
        _, ran = statements(lambda s: s.shortlist_head())
        assert len(ran) <= 3, ran

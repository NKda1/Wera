"""A5 (30 Nov): one board fetch serves every account that watches the company.

A board's answer is kept in Redis under `ats:{vendor}:{token}` for about a day, so two accounts whose
watchlist runs ask for the same employer make one request between them. The same path keeps the
request rate to one a second per host, and holds a vendor back when it keeps failing, without counting
the boards it held back as failures. Redis here is fakeredis; the HTTP layer is a stub that counts.
"""

import fakeredis
import httpx
import pytest
from sqlalchemy import select

from wera_agent.config import Company
from wera_agent.db.models import CompanyRow
from wera_agent.db.session import transaction
from wera_agent.services import companies as watchlist
from wera_agent.sources import ats_feeds, provider_guard
from wera_agent.sources.provider_guard import Guard, board_cache_key

ACME = Company(name="Acme", vendor="greenhouse", token="acme")  # type: ignore[arg-type]
BETA = Company(name="Beta", vendor="greenhouse", token="beta")  # type: ignore[arg-type]
LEVER = Company(name="Lark", vendor="lever", token="lark")  # type: ignore[arg-type]
BODY = {
    "jobs": [
        {
            "id": 1,
            "title": "Analyst",
            "company_name": "Acme",
            "absolute_url": "https://boards.example/acme/1",
            "location": {"name": "London"},
            "content": "<p>Do analysis.</p>",
        }
    ]
}


class Reply:
    def __init__(self, status: int = 200, body=None, text: str = ""):
        self.status_code = status
        self._body = body
        self.text = text

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "failed", request=httpx.Request("GET", "https://x"), response=httpx.Response(self.status_code)
            )


@pytest.fixture
def redis():
    return fakeredis.FakeRedis(decode_responses=True)


@pytest.fixture
def asked(monkeypatch):
    """Every request the feed layer makes, by URL, answered by whatever `reply` says."""
    calls: list[str] = []
    state = {"reply": lambda url: Reply(200, BODY)}

    def request(method, url, **kwargs):
        calls.append(url)
        return state["reply"](url)

    monkeypatch.setattr(ats_feeds, "request", request)
    monkeypatch.setattr(provider_guard, "PACE_MS", 0)  # no real waiting between requests in these tests
    return calls, state


class TestOneFetchServesEveryAccount:
    def test_two_accounts_watching_one_board_are_one_request(self, redis, asked):
        calls, _ = asked
        first = ats_feeds.fetch_all([ACME], redis=redis)  # account A's watchlist run
        second = ats_feeds.fetch_all([ACME], redis=redis)  # account B's, the same day
        assert len(calls) == 1
        assert first.answered == second.answered == {"greenhouse:acme"}
        assert [j.title for j in second.jobs] == ["Analyst"]

    def test_the_answer_is_kept_under_the_board_key_for_about_a_day(self, redis, asked):
        ats_feeds.fetch_all([ACME], redis=redis)
        key = board_cache_key("greenhouse", "acme")
        assert key == "ats:greenhouse:acme"
        ttl = redis.ttl(key)
        assert 0 < ttl <= provider_guard.BOARD_TTL_SECONDS

    def test_a_board_nobody_fetched_is_fetched_once_each_for_each_company(self, redis, asked):
        calls, _ = asked
        ats_feeds.fetch_all([ACME, BETA, ACME], redis=redis)
        assert sorted(calls) == sorted(
            [
                "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true",
                "https://boards-api.greenhouse.io/v1/boards/beta/jobs?content=true",
            ]
        )

    def test_a_failed_fetch_is_never_kept(self, redis, asked):
        calls, state = asked
        state["reply"] = lambda url: Reply(404)
        ats_feeds.fetch_all([ACME], redis=redis)
        state["reply"] = lambda url: Reply(200, BODY)
        result = ats_feeds.fetch_all([ACME], redis=redis)
        assert len(calls) == 2
        assert result.answered == {"greenhouse:acme"}

    def test_without_redis_every_run_fetches_as_before(self, asked):
        calls, _ = asked
        ats_feeds.fetch_all([ACME], redis=None)
        ats_feeds.fetch_all([ACME], redis=None)
        assert len(calls) == 2

    def test_discovery_still_confirms_with_no_shared_state(self, asked, monkeypatch):
        calls, _ = asked
        monkeypatch.setattr(ats_feeds, "shared_redis", lambda: None)
        assert ats_feeds.fetch_all([ACME]).answered == {"greenhouse:acme"}


class TestTheThrottle:
    def test_one_host_is_asked_no_faster_than_the_pace(self, redis):
        slept: list[float] = []
        guard = Guard(redis, "ats-greenhouse", sleep=slept.append)
        guard.pace("boards-api.greenhouse.io")
        assert slept == []  # the first request is due at once
        guard.pace("boards-api.greenhouse.io")
        assert slept, "a second request inside the pace waits"
        assert sum(slept) <= provider_guard.PACE_MAX_WAIT_SECONDS + provider_guard.PACE_RETRY_SECONDS

    def test_another_host_is_not_held_by_the_first(self, redis):
        slept: list[float] = []
        guard = Guard(redis, "ats-lever", sleep=slept.append)
        guard.pace("boards-api.greenhouse.io")
        guard.pace("api.lever.co")
        assert slept == []

    def test_a_wait_that_runs_long_goes_ahead_anyway(self, redis):
        slept: list[float] = []
        guard = Guard(redis, "ats-greenhouse", sleep=slept.append)
        guard.pace("boards-api.greenhouse.io")
        guard.pace("boards-api.greenhouse.io")
        assert len(slept) <= int(provider_guard.PACE_MAX_WAIT_SECONDS / provider_guard.PACE_RETRY_SECONDS)

    def test_without_redis_there_is_no_pace_to_keep(self):
        slept: list[float] = []
        guard = Guard(None, "ats-greenhouse", sleep=slept.append)
        guard.pace("boards-api.greenhouse.io")
        guard.pace("boards-api.greenhouse.io")
        assert slept == []


class TestTheBreakerPerVendor:
    def test_a_rate_limit_holds_the_vendor_and_not_the_others(self, redis, asked):
        calls, state = asked
        state["reply"] = lambda url: Reply(429) if "greenhouse" in url else Reply(200, [])  # Lever's list is a bare list
        result = ats_feeds.fetch_all([ACME, BETA, LEVER], redis=redis)
        # The 429 on Acme opens the breaker, so Beta, the next greenhouse board in the same run, is held too.
        assert "greenhouse:acme" not in result.answered
        assert result.skipped == {"greenhouse:beta"}
        assert result.answered == {"lever:lark"}
        # The next run asks nothing of greenhouse at all: it is paused. Lever was kept by the run before, so
        # it isn't asked either.
        calls.clear()
        held = ats_feeds.fetch_all([ACME, BETA, LEVER], redis=redis)
        assert calls == []
        assert held.skipped == {"greenhouse:acme", "greenhouse:beta"}
        assert held.answered == {"lever:lark"}

    def test_a_paused_board_is_not_a_failure_for_the_watchlist(self, migrated, redis, asked):
        _, state = asked
        state["reply"] = lambda url: Reply(429)
        ats_feeds.fetch_all([ACME], redis=redis)
        held = ats_feeds.fetch_all([ACME], redis=redis)
        assert held.skipped == {"greenhouse:acme"}
        with transaction() as session:
            company = Company(name="Acme", vendor="greenhouse", token="acme")  # type: ignore[arg-type]
            watchlist.upsert_found(session, [company], titles=[], countries=[], today=watchlist.today_of(0))
            watchlist.record_feed(session, [company], answered=held.answered, job_counts={}, skipped=held.skipped)  # type: ignore[arg-type]
        with transaction() as session:
            row = session.scalars(select(CompanyRow).where(CompanyRow.token == "acme")).one()
            assert row.consecutive_failures == 0

    def test_server_errors_open_the_breaker_after_three(self, redis, asked):
        calls, state = asked
        state["reply"] = lambda url: Reply(503)
        for company in (ACME, BETA):
            ats_feeds.fetch_all([company], redis=redis)
        assert len(calls) == 2
        # The third failure opens it: the next board is not asked at all.
        ats_feeds.fetch_all([Company(name="Gamma", vendor="greenhouse", token="gamma")], redis=redis)  # type: ignore[arg-type]
        assert len(calls) == 3
        held = ats_feeds.fetch_all([Company(name="Delta", vendor="greenhouse", token="delta")], redis=redis)  # type: ignore[arg-type]
        assert len(calls) == 3
        assert held.skipped == {"greenhouse:delta"}

    def test_a_missing_board_is_its_own_failure_and_opens_nothing(self, redis, asked):
        calls, state = asked
        state["reply"] = lambda url: Reply(404)
        for token in ("g1", "g2", "g3", "g4"):
            ats_feeds.fetch_all([Company(name=token, vendor="greenhouse", token=token)], redis=redis)  # type: ignore[arg-type]
        assert len(calls) == 4
        assert Guard(redis, "ats-greenhouse").open_for() == 0

    def test_a_transport_error_counts_against_the_vendor(self, redis, asked, monkeypatch):
        def broken(method, url, **kwargs):
            raise httpx.ConnectError("refused")

        monkeypatch.setattr(ats_feeds, "request", broken)
        for token in ("h1", "h2", "h3"):
            ats_feeds.fetch_all([Company(name=token, vendor="greenhouse", token=token)], redis=redis)  # type: ignore[arg-type]
        assert Guard(redis, "ats-greenhouse").open_for() > 0
        assert Guard(redis, "ats-lever").open_for() == 0

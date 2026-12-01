"""Phase 5: how the job APIs behave under pressure from many accounts.

Every provider keeps to its daily share, a remembered answer is served past it, and every request
goes through one pooled client rather than a new connection each time.
"""

import fakeredis
import pytest

from wera_agent import http
from wera_agent.config import BreakerConfig, GuardConfig
from wera_agent.sources import feeds
from wera_agent.sources.provider_guard import Guard, answer_key

CONFIG = GuardConfig(
    cache_minutes=180,
    lock_seconds=2,
    breaker=BreakerConfig(failures=3, window_seconds=60, open_seconds=60),
    daily={"adzuna": 200},
    stop_at=0.8,
)
URL = "https://api.adzuna.com/v1/api/jobs/gb/search/1"


@pytest.fixture
def redis():
    return fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)


def guard(redis) -> Guard:
    return Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None)


class TestTheDailyShareIsEnforced:
    def test_a_job_api_past_its_share_makes_no_call(self, redis, monkeypatch):
        g = guard(redis)
        g.count(n=170)  # 170 of 200 used, and the search stops at 80% of it, which is 160
        monkeypatch.setattr(feeds, "request", lambda *a, **k: pytest.fail("a call was made past the daily share"))
        assert feeds.call(g, "adzuna", URL, params={"what": "analyst"}) == (None, "daily budget reached")

    def test_a_remembered_answer_is_served_past_the_share(self, redis, monkeypatch):
        g = guard(redis)
        params = {"what": "analyst"}
        g.remember(answer_key("adzuna", URL, sorted(params.items()), None), {"results": []})
        g.count(n=190)
        monkeypatch.setattr(feeds, "request", lambda *a, **k: pytest.fail("a remembered answer was refetched"))
        value, how = feeds.call(g, "adzuna", URL, params=params)
        assert value == {"results": []} and how == "cached"

    def test_a_provider_with_no_share_is_never_refused_for_one(self, redis):
        g = Guard(redis, "reed", config=CONFIG, sleep=lambda _s: None)
        assert g.spent() is False


class TestOneClientForEveryRequest:
    def test_every_request_shares_one_pooled_client(self):
        assert http._client() is http._client()

    def test_the_pool_has_a_ceiling(self):
        limits = http._client()._transport._pool._max_connections  # noqa: SLF001 — the ceiling is the point
        assert limits == http.MAX_CONNECTIONS


class TestJobApiRetries:
    def test_a_transport_error_is_retried_and_then_answered(self, redis, monkeypatch):
        import httpx

        calls = []

        def flaky(method, url, **kwargs):
            calls.append(url)
            if len(calls) == 1:
                raise httpx.ConnectError("blip")
            return httpx.Response(200, json={"results": []}, request=httpx.Request(method, url))

        monkeypatch.setattr(feeds, "request", flaky)
        g = Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None)
        value, how = feeds.call(g, "adzuna", URL, params={"what": "retry"})
        assert value == {"results": []} and len(calls) == 2

    def test_a_429_is_never_retried(self, redis, monkeypatch):
        import httpx

        calls = []

        def limited(method, url, **kwargs):
            calls.append(url)
            return httpx.Response(429, request=httpx.Request(method, url))

        monkeypatch.setattr(feeds, "request", limited)
        g = Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None)
        assert feeds.call(g, "adzuna", URL, params={"what": "limited"})[0] is None
        assert len(calls) == 1 and g.open_for() > 0

    def test_a_5xx_is_retried_at_most_the_retry_count(self, redis, monkeypatch):
        import httpx

        calls = []

        def broken(method, url, **kwargs):
            calls.append(url)
            return httpx.Response(503, request=httpx.Request(method, url))

        monkeypatch.setattr(feeds, "request", broken)
        g = Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None)
        feeds.call(g, "adzuna", URL, params={"what": "down"})
        assert len(calls) == feeds.JOB_API_RETRIES + 1


class TestFairShare:
    """30 Nov: one account can't use a provider's whole day. The day's share is split between the accounts
    calling it today, with a floor, so the others keep their part."""

    def test_two_accounts_split_the_day_and_one_cannot_use_the_others_part(self, redis):
        ana = Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None, account="ana")
        ben = Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None, account="ben")
        ben.count(1)  # ben is calling today, so the share is split two ways: 160 / 2 = 80 each
        assert ana.account_share() == 80
        ana.count(80)
        assert ana.account_spent() is True
        assert ben.account_spent() is False

    def test_the_floor_keeps_an_account_going_however_many_are_calling(self, redis):
        many = GuardConfig(**{**CONFIG.model_dump(), "daily": {"adzuna": 10}})
        g = Guard(redis, "adzuna", config=many, sleep=lambda _s: None, account="ana")
        for name in ("a", "b", "c", "d", "e", "f"):
            Guard(redis, "adzuna", config=many, sleep=lambda _s: None, account=name).count(1)
        assert g.account_share() == feeds_floor()

    def test_a_remembered_answer_is_still_served_past_an_accounts_share(self, redis, monkeypatch):
        ana = Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None, account="ana")
        params = {"what": "analyst"}
        ana.remember(answer_key("adzuna", URL, sorted(params.items()), None), {"results": []})
        ana.count(90)
        monkeypatch.setattr(feeds, "request", lambda *a, **k: pytest.fail("a remembered answer was refetched"))
        assert feeds.call(ana, "adzuna", URL, params=params)[1] == "cached"


def feeds_floor() -> int:
    from wera_agent.sources.provider_guard import ACCOUNT_FLOOR

    return ACCOUNT_FLOOR

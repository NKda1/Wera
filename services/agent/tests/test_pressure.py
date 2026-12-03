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
        ben.count(1)  # ben is calling today, so the share is split two ways: 128 / 2 = 64 each (a search keeps 20% back)
        assert ana.account_share() == 64
        ana.count(64)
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


class TestTheCheckAndTheCountAreOneStep:
    """31 Nov: `Guard.take` checks the day and the account's share and counts the call in one atomic step, so
    two runs can't both take the last of a day's share."""

    def test_a_take_past_the_ceiling_is_refused_and_counts_nothing(self, redis):
        g = guard(redis)  # adzuna, 200 a day: searches stop at 128 (80%, less the 20% kept for scheduled runs)
        verdicts = [g.take() for _ in range(130)]
        assert verdicts.count("ok") == 128 and verdicts[-1] == "daily_budget"
        assert g.used_today() == 128

    def test_concurrent_takes_never_pass_the_ceiling(self, redis):
        import threading

        config = GuardConfig(**{**CONFIG.model_dump(), "daily": {"adzuna": 25}})  # 25 * 0.8 * 0.8 = 16
        verdicts: list[str] = []
        lock = threading.Lock()

        def one() -> None:
            verdict = Guard(redis, "adzuna", config=config, sleep=lambda _s: None, account="ana").take()
            with lock:
                verdicts.append(verdict)

        threads = [threading.Thread(target=one) for _ in range(40)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert verdicts.count("ok") == 16
        assert Guard(redis, "adzuna", config=config, account="ana").used_today() == 16

    def test_an_account_past_its_share_is_refused_with_that_reason(self, redis):
        ana = Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None, account="ana")
        Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None, account="ben").count(1)
        # two callers: 128 / 2 = 64 each; ana takes her 64 then is refused for her share
        assert all(ana.take() == "ok" for _ in range(64))
        assert ana.take() == "account_share"

    def test_a_lookup_may_use_the_whole_day_and_is_not_split(self, redis):
        ana = Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None, account="ana")
        Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None, account="ben").count(1)
        assert all(ana.take(lookups=True) == "ok" for _ in range(199))
        assert ana.take(lookups=True) == "daily_budget"

    def test_a_scheduled_run_keeps_the_share_the_reserve_holds_back(self, redis):
        scheduled = Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None, scheduled=True)
        assert scheduled._search_ceiling() == 160  # 200 * 0.8, the whole of the searches' share
        assert guard(redis)._search_ceiling() == 128  # an interactive search stops 20% short of it

    def test_a_scheduled_run_context_makes_its_guards_scheduled(self, redis):
        from wera_agent.sources.provider_guard import scheduled_run

        assert guard(redis).scheduled is False
        with scheduled_run():
            assert Guard(redis, "adzuna", config=CONFIG).scheduled is True
        assert guard(redis).scheduled is False

    def test_a_refusal_is_recorded_for_the_run_to_read(self, redis):
        g = guard(redis)
        g.count(128)
        assert g.take() == "daily_budget"
        assert g.refusals_today() == {"adzuna|daily": 1}
        assert Guard(redis, "adzuna", config=CONFIG, account="ben").refusals_today() == {}

    def test_redis_that_cannot_run_the_check_never_stops_a_call(self, redis, monkeypatch):
        g = guard(redis)

        def no_scripting(_src):
            raise RuntimeError("no scripting")

        monkeypatch.setattr(redis, "register_script", no_scripting)
        assert g.take() == "ok"

    def test_a_feed_refused_for_the_day_says_so_and_makes_no_call(self, redis, monkeypatch):
        g = guard(redis)
        g.count(128)
        monkeypatch.setattr(feeds, "request", lambda *a, **k: pytest.fail("a call was made past the share"))
        assert feeds.call(g, "adzuna", URL, params={"what": "analyst"}) == (None, "daily budget reached")

    def test_a_feed_refused_for_the_account_says_so(self, redis, monkeypatch):
        ana = Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None, account="ana")
        Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None, account="ben").count(1)
        ana.count(64)
        monkeypatch.setattr(feeds, "request", lambda *a, **k: pytest.fail("a call was made past the share"))
        assert feeds.call(ana, "adzuna", URL, params={"what": "analyst"}) == (None, "your share of the day is used")


class TestPollingAndTheClient:
    def test_a_waiter_polls_at_half_a_second_backing_off_to_two(self, redis):
        from wera_agent.sources import provider_guard

        assert provider_guard.POLL_SECONDS == 0.5 and provider_guard.POLL_MAX_SECONDS == 2.0
        slept: list[float] = []
        now = [0.0]

        def tick(s: float) -> None:
            slept.append(s)
            now[0] += s

        waiter = Guard(redis, "adzuna", config=CONFIG, sleep=tick, clock=lambda: now[0])
        redis.set("wera:lock:k", "someone")
        assert waiter.wait_for("k") is None
        assert all(s <= 2.0 * 1.2 for s in slept) and len(slept) <= 2 * CONFIG.lock_seconds / 0.5

    def test_connect_makes_one_client_and_pings_it_only_now_and_then(self, monkeypatch):
        from types import SimpleNamespace

        import redis as redis_lib

        from wera_agent.sources import targets

        made, pings = [], []

        class Fake:
            def __init__(self):
                made.append(self)

            def ping(self):
                pings.append(1)
                return True

        monkeypatch.setattr(redis_lib.Redis, "from_url", staticmethod(lambda *a, **k: Fake()))
        monkeypatch.setattr(targets, "_client", None)
        monkeypatch.setattr(targets, "get_settings", lambda: SimpleNamespace(wera_demo_mode=False, redis_url="redis://x"))
        first = targets.connect()
        assert targets.connect() is first and targets.connect() is first
        assert len(made) == 1 and len(pings) == 1


class TestTheDayRollups:
    """Phase 6: each account's row written at each call, the day's total from the Redis meters at midnight."""

    def test_a_call_and_a_refusal_are_written_for_the_account(self, redis, migrated):
        from sqlalchemy import select

        from wera_agent.db.models import ProviderCallsDailyRow
        from wera_agent.db.session import transaction

        g = Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None, account="ana", today=lambda: "2026-11-30")
        g.count(3)
        g.take(lookups=True)
        g.count(125)
        assert g.take() == "daily_budget"
        with transaction("ana") as session:
            row = session.scalars(select(ProviderCallsDailyRow).where(ProviderCallsDailyRow.provider == "adzuna")).one()
            assert (row.day, row.account, row.calls, row.refusals) == ("2026-11-30", "ana", 129, 1)

    def test_the_midnight_snapshot_writes_the_days_totals(self, redis, monkeypatch):
        from wera_agent.services import provider_rollups

        written: list[tuple] = []
        monkeypatch.setattr(provider_rollups, "_set_total", lambda p, d, **kw: written.append((p, d, kw)))
        g = Guard(redis, "adzuna", config=CONFIG, sleep=lambda _s: None, account="ana", today=lambda: "2026-11-29")
        g.count(40)
        ana = Guard(redis, "adzuna", config=CONFIG, account="ana", today=lambda: "2026-11-29")
        ana.take(2)
        redis.hincrby("wera-meter:refused:2026-11-29", "adzuna|ana|daily", 3)
        assert provider_rollups.snapshot(redis, "2026-11-29") >= 1
        assert ("adzuna", "2026-11-29", {"calls": 42, "refusals": 3}) in written

    def test_the_snapshot_without_redis_writes_nothing(self):
        from wera_agent.services import provider_rollups

        assert provider_rollups.snapshot(None, "2026-11-29") == 0


class TestRefusalsInTheSummary:
    def test_a_refusal_reads_as_a_sentence_with_how_many_were_not_sent(self):
        from wera_agent.graphs.intake import refusal_texts

        assert refusal_texts({"serper|account": 1}) == ["serper: your share of the day is used (1 search not sent)"]
        assert refusal_texts({"serper|account": 12, "serper|daily": 2, "adzuna|account": 3}) == [
            "adzuna: your share of the day is used (3 searches not sent)",
            "serper: your share of the day is used (12 searches not sent)",
            "serper: today's daily budget is spent (2 searches not sent)",
        ]

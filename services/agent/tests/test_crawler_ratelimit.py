"""M32 (8 Dec): the crawler's turns — a token bucket per host, a cap per vendor, AIMD, and a bounded wait.

Redis is fakeredis, with `lupa` running the Lua scripts; the clock is injected, and `sleep` moves it,
so "it waited 4.5 seconds" is exact and instant. Every behaviour is checked twice: through Redis, and
through the in-process buckets a crawler falls back to without one.
"""

import fakeredis
import pytest

from wera_agent.config import CrawlerConfig, CrawlerHost
from wera_agent.crawler import ratelimit
from wera_agent.crawler.ratelimit import RateLimiter


class Clock:
    """Wall time that only moves when someone sleeps."""

    def __init__(self) -> None:
        self.t = 1_765_195_200.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.t += seconds


CONFIG = CrawlerConfig(
    hosts={
        "boards-api.greenhouse.io": CrawlerHost(rps=2, burst=1),
        "api.lever.co": CrawlerHost(rps=1, burst=3),
        "*.recruitee.com": CrawlerHost(rps=10, burst=1),
    },
    default_rps=0.5,
    default_burst=1,
    vendor_caps={"recruitee": 1.0},
    max_wait_seconds=30,
    shared_limits=True,  # these cases cover the shared buckets; the default keeps them in the process
)


@pytest.fixture(params=["redis", "local"])
def limiter(request) -> tuple[RateLimiter, Clock]:
    clock = Clock()
    redis = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True) if request.param == "redis" else None
    return RateLimiter(redis, CONFIG, clock=clock, sleep=clock.sleep), clock


def test_the_limits_come_from_the_host_its_pattern_or_the_defaults():
    rl = RateLimiter(None, CONFIG)
    assert rl.limits("boards-api.greenhouse.io") == ratelimit.Limits(2.0, 1.0)
    # A tenant subdomain falls under its vendor's pattern, and takes the vendor's cap.
    assert rl.limits("acme.recruitee.com", "recruitee") == ratelimit.Limits(10.0, 1.0, 1.0, 1.0)
    assert rl.limits("recruitee.com.evil.example") == ratelimit.Limits(0.5, 1.0)
    assert rl.limits("unknown.example", "lever") == ratelimit.Limits(0.5, 1.0)


class TestTheBucket:
    def test_a_host_is_asked_no_faster_than_its_rate(self, limiter):
        rl, clock = limiter
        start = clock.t
        for _ in range(10):
            assert rl.acquire("boards-api.greenhouse.io")
        # Two a second with a burst of one: the first goes at once, each of the other nine half a second on.
        assert clock.t - start == pytest.approx(4.5, abs=1e-3)

    def test_a_quiet_host_allows_its_burst_at_once(self, limiter):
        rl, clock = limiter
        start = clock.t
        for _ in range(3):
            assert rl.acquire("api.lever.co")
        assert clock.t == start
        assert rl.acquire("api.lever.co")
        assert clock.t - start == pytest.approx(1.0, abs=1e-3)

    def test_hosts_have_their_own_buckets(self, limiter):
        rl, clock = limiter
        start = clock.t
        assert rl.acquire("boards-api.greenhouse.io")
        assert rl.acquire("api.lever.co")
        assert clock.t == start

    def test_a_vendor_cap_holds_across_its_tenants_hosts(self, limiter):
        rl, clock = limiter
        start = clock.t
        for n in range(6):
            assert rl.acquire(f"tenant{n % 3}.recruitee.com", "recruitee")
        # Each tenant may go ten a second, but Recruitee as a whole one a second.
        assert clock.t - start == pytest.approx(5.0, abs=1e-3)

    def test_it_never_sends_without_a_turn_it_gives_up_instead(self, limiter):
        rl, clock = limiter
        assert rl.acquire("boards-api.greenhouse.io")
        start = clock.t
        # The next turn is half a second away: further than this caller will wait.
        assert rl.acquire("boards-api.greenhouse.io", max_wait=0.1) is False
        assert clock.t == start  # and it didn't sit out the wait before saying so
        assert rl.acquire("boards-api.greenhouse.io", max_wait=1)

    def test_turns_are_counted_per_host_for_the_status(self, limiter):
        rl, _ = limiter
        for _ in range(3):
            rl.acquire("api.lever.co")
        rl.acquire("boards-api.greenhouse.io")
        assert rl.recent_requests() == {"api.lever.co": 3, "boards-api.greenhouse.io": 1}


class TestAimd:
    def test_a_429_halves_the_rate_and_successes_creep_it_back_never_past_the_cap(self, limiter):
        rl, _ = limiter
        host = "boards-api.greenhouse.io"
        assert rl.penalise(host) == pytest.approx(1.0)
        assert rl.rate(host) == pytest.approx(1.0)
        assert rl.penalise(host) == pytest.approx(0.5)
        for _ in range(3):
            rl.reward(host)
        assert rl.rate(host) == pytest.approx(0.5 + 3 * 0.2)
        for _ in range(20):
            rl.reward(host)
        assert rl.rate(host) == pytest.approx(2.0)

    def test_the_rate_never_falls_below_its_floor(self, limiter):
        rl, _ = limiter
        for _ in range(20):
            rl.penalise("boards-api.greenhouse.io")
        assert rl.rate("boards-api.greenhouse.io") == pytest.approx(2.0 * ratelimit.FLOOR_SHARE)

    def test_a_slowed_host_is_paced_at_its_slower_rate(self, limiter):
        rl, clock = limiter
        host = "boards-api.greenhouse.io"
        rl.penalise(host)  # 2 → 1 a second, and the bucket emptied
        start = clock.t
        for _ in range(3):
            assert rl.acquire(host)
        assert clock.t - start == pytest.approx(3.0, abs=1e-3)

    def test_retry_after_is_honoured(self, limiter):
        rl, clock = limiter
        host = "api.lever.co"
        rl.penalise(host, retry_after=12)
        start = clock.t
        # Twelve seconds is past a five-second wait: refused at once, not sent early.
        assert rl.acquire(host, max_wait=5) is False
        assert clock.t == start
        assert rl.acquire(host)
        assert clock.t - start >= 12

    def test_a_healthy_hosts_success_costs_no_redis_command(self):
        clock = Clock()
        redis = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
        rl = RateLimiter(redis, CONFIG, clock=clock, sleep=clock.sleep)
        rl.reward("api.lever.co")
        assert redis.keys("*") == []


def test_a_redis_that_fails_leaves_the_pacing_to_this_process():
    class Broken:
        def register_script(self, source):
            def run(**kwargs):
                raise ConnectionError("down")

            return run

    clock = Clock()
    rl = RateLimiter(Broken(), CONFIG, clock=clock, sleep=clock.sleep)
    start = clock.t
    for _ in range(3):
        assert rl.acquire("boards-api.greenhouse.io")
    assert rl.redis is None
    assert clock.t - start == pytest.approx(1.0, abs=1e-3)


class TestOneCrawlerKeepsItsTurnsToItself:
    """21 Dec: a turn in Redis was one script and three or four commands inside it, for every request the
    crawler sent — most of the 184k Upstash requests on its first full day (20 Dec), which took the free
    tier's 500k a month. One crawler process paces in its own buckets unless `crawler.shared_limits`."""

    def test_by_default_a_turn_sends_nothing_to_redis(self):
        clock = Clock()
        redis = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
        limiter = RateLimiter(redis, CONFIG.model_copy(update={"shared_limits": False}), clock=clock, sleep=clock.sleep)
        for _ in range(5):
            assert limiter.acquire("api.lever.co", "lever")
        limiter.penalise("api.lever.co", "lever")
        assert redis.keys("*") == []

    def test_still_paced_in_the_process(self):
        clock = Clock()
        limiter = RateLimiter(fakeredis.FakeRedis(decode_responses=True), CONFIG.model_copy(update={"shared_limits": False}), clock=clock, sleep=clock.sleep)
        for _ in range(4):
            limiter.acquire("api.lever.co")
        assert clock.slept  # burst 3 at 1 a second: the fourth waited

    def test_shared_when_several_crawlers_say_so(self):
        clock = Clock()
        redis = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
        RateLimiter(redis, CONFIG, clock=clock, sleep=clock.sleep).acquire("api.lever.co", "lever")
        assert redis.keys("*")

    def test_the_shipped_default_is_one_crawler(self):
        assert CrawlerConfig().shared_limits is False

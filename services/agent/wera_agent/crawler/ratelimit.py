"""Whose turn it is (M32, 8 Dec): a token bucket per host, a cap per vendor, shared through Redis.

`Guard.pace` allowed one request a second per host and, after waiting five seconds, sent anyway: a
throttle that could slow a fetch but never stop one. That was right for a person's watchlist run,
which must finish; it is wrong for a crawler sending tens of thousands of requests a day, where
"anyway" is exactly the burst a board's operator notices. So here:

* **A bucket per host**, `rps` tokens a second up to `burst`, in one Lua script so every crawler
  process takes from the same bucket. `crawler.hosts` sets each (`*.recruitee.com` names every tenant).
* **A cap per vendor** across all of its hosts (`crawler.vendor_caps`): each Recruitee employer is
  its own subdomain, but twenty of them at a second each is twenty a second to one infrastructure.
  A request takes a token from both, in the same script.
* **AIMD.** A 429 or a 5xx halves that host's rate (never below a sixteenth of it), and a
  `Retry-After` holds the host until then; each success adds a tenth back, never past the
  configured rate. The rate lives beside the bucket and expires with it, so a host left alone for an
  hour starts again at its full rate.
* **It waits for a token**, up to `max_wait_seconds`, then says no: the caller leaves that board
  for the next cycle rather than sending without a turn.

Without Redis (or with one that won't answer) the same buckets live in this process alone, which
is right for one crawler and still polite. Keys live under `wera-meter:` like the breakers, so
"Clear jobs" leaves them alone. Each grant is also counted in ten-minute buckets per host, in the
same script, for `wera crawl status`. The clock is wall time (`time.time`), so processes agree on it;
tests inject their own clock and sleep.
"""

import math
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import logfire

from ..config import CrawlerConfig, wera
from ..sources.provider_guard import METER, _script

PREFIX = f"{METER}crawl:"
HOSTS = f"{PREFIX}host:"
VENDORS = f"{PREFIX}vendor:"
REQUESTS = f"{PREFIX}requests:"
# A bucket outlives a quiet hour, then goes, with any reduced rate in it.
BUCKET_TTL_SECONDS = 3600
# Grants are counted in ten-minute buckets, kept two hours: `recent_requests` sums the last six.
REQUEST_BUCKET_SECONDS = 600
RECENT_BUCKETS = 6
REQUESTS_TTL_SECONDS = 2 * 3600
# AIMD: a penalty halves the rate down to this share of the configured one; a success adds this share back.
FLOOR_SHARE = 1 / 16
STEP_SHARE = 0.1
MIN_RPS = 0.01
# Float slack, so a bucket refilled to 0.9999999 of a token counts as one.
EPSILON = 1e-6

# One request's turn, checked and taken in one step. KEYS: host bucket, vendor bucket, the grants' counter.
# ARGV: now, host rate (configured), host burst, vendor rate (0: no cap), vendor burst, bucket ttl, host,
# counter ttl. Returns {seconds to wait (0: taken), the host's current rate}, as strings: Redis would
# truncate a Lua number to an integer.
ACQUIRE = """
local now = tonumber(ARGV[1])
local cap = tonumber(ARGV[2])
local burst = tonumber(ARGV[3])
local vrate = tonumber(ARGV[4])
local vburst = tonumber(ARGV[5])
local ttl = tonumber(ARGV[6])
local h = redis.call('HMGET', KEYS[1], 'tokens', 'ts', 'rate', 'hold')
local rate = tonumber(h[3]) or cap
if rate > cap then rate = cap end
local hold = tonumber(h[4]) or 0
if hold > now then return {tostring(hold - now), tostring(rate)} end
local tokens = tonumber(h[1]) or burst
local ts = tonumber(h[2]) or now
if now > ts then tokens = math.min(burst, tokens + (now - ts) * rate) end
local wait = 0
if tokens < 1 - 1e-6 then wait = (1 - tokens) / rate end
local vtokens = 0
if vrate > 0 then
  local v = redis.call('HMGET', KEYS[2], 'tokens', 'ts')
  vtokens = tonumber(v[1]) or vburst
  local vts = tonumber(v[2]) or now
  if now > vts then vtokens = math.min(vburst, vtokens + (now - vts) * vrate) end
  if vtokens < 1 - 1e-6 then wait = math.max(wait, (1 - vtokens) / vrate) end
end
if wait > 0 then return {tostring(wait), tostring(rate)} end
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens - 1), 'ts', tostring(now))
redis.call('EXPIRE', KEYS[1], ttl)
if vrate > 0 then
  redis.call('HSET', KEYS[2], 'tokens', tostring(vtokens - 1), 'ts', tostring(now))
  redis.call('EXPIRE', KEYS[2], ttl)
end
redis.call('HINCRBY', KEYS[3], ARGV[7], 1)
redis.call('EXPIRE', KEYS[3], tonumber(ARGV[8]))
return {'0', tostring(rate)}
"""

# A 429 or a 5xx: halve the host's rate (not below the floor), empty its bucket, and hold it until a
# Retry-After has passed. KEYS: host bucket. ARGV: now, rate (configured), floor, Retry-After seconds
# (0: none), bucket ttl. Returns the new rate.
PENALISE = """
local now = tonumber(ARGV[1])
local cap = tonumber(ARGV[2])
local floor = tonumber(ARGV[3])
local after = tonumber(ARGV[4])
local rate = tonumber(redis.call('HGET', KEYS[1], 'rate') or cap)
if rate > cap then rate = cap end
rate = math.max(floor, rate / 2)
redis.call('HSET', KEYS[1], 'rate', tostring(rate), 'tokens', '0', 'ts', tostring(now))
if after > 0 then
  local hold = tonumber(redis.call('HGET', KEYS[1], 'hold') or '0')
  if now + after > hold then redis.call('HSET', KEYS[1], 'hold', tostring(now + after)) end
end
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[5]))
return tostring(rate)
"""

# A success on a host whose rate is down: add a step back, and forget the reduction once it reaches the
# configured rate. KEYS: host bucket. ARGV: rate (configured), step. Returns the new rate.
REWARD = """
local cap = tonumber(ARGV[1])
local raw = redis.call('HGET', KEYS[1], 'rate')
if not raw then return tostring(cap) end
local rate = math.min(cap, tonumber(raw) + tonumber(ARGV[2]))
if rate >= cap - 1e-6 then
  rate = cap
  redis.call('HDEL', KEYS[1], 'rate')
else
  redis.call('HSET', KEYS[1], 'rate', tostring(rate))
end
return tostring(rate)
"""


@dataclass(frozen=True)
class Limits:
    """One request's limits: its host's rate and burst, and its vendor's cap (0: none)."""

    rps: float
    burst: float
    vendor_rps: float = 0.0
    vendor_burst: float = 0.0


def request_bucket(now: float) -> int:
    """The ten-minute bucket `now` (epoch seconds) falls in."""
    return int(now // REQUEST_BUCKET_SECONDS)


@dataclass
class _Bucket:
    tokens: float
    ts: float
    rate: float | None = None  # a reduced rate, None at the configured one
    hold: float = 0.0


class _Local:
    """The same buckets in this process alone: no Redis, or one that won't answer."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.hosts: dict[str, _Bucket] = {}
        self.vendors: dict[str, _Bucket] = {}
        self.granted: Counter[tuple[int, str]] = Counter()

    @staticmethod
    def _refill(bucket: _Bucket, rate: float, burst: float, now: float) -> float:
        return min(burst, bucket.tokens + max(now - bucket.ts, 0.0) * rate)

    def acquire(self, host: str, vendor: str | None, limits: Limits, now: float) -> tuple[float, float]:
        with self.lock:
            bucket = self.hosts.setdefault(host, _Bucket(limits.burst, now))
            rate = min(bucket.rate or limits.rps, limits.rps)
            if bucket.hold > now:
                return bucket.hold - now, rate
            tokens = self._refill(bucket, rate, limits.burst, now)
            wait = (1 - tokens) / rate if tokens < 1 - EPSILON else 0.0
            vbucket = None
            vtokens = 0.0
            if vendor and limits.vendor_rps > 0:
                vbucket = self.vendors.setdefault(vendor, _Bucket(limits.vendor_burst, now))
                vtokens = self._refill(vbucket, limits.vendor_rps, limits.vendor_burst, now)
                if vtokens < 1 - EPSILON:
                    wait = max(wait, (1 - vtokens) / limits.vendor_rps)
            if wait > 0:
                return wait, rate
            bucket.tokens, bucket.ts = tokens - 1, now
            if vbucket is not None:
                vbucket.tokens, vbucket.ts = vtokens - 1, now
            self.granted[(request_bucket(now), host)] += 1
            return 0.0, rate

    def penalise(self, host: str, limits: Limits, floor: float, after: float, now: float) -> float:
        with self.lock:
            bucket = self.hosts.setdefault(host, _Bucket(limits.burst, now))
            rate = max(floor, min(bucket.rate or limits.rps, limits.rps) / 2)
            bucket.rate, bucket.tokens, bucket.ts = rate, 0.0, now
            if after > 0:
                bucket.hold = max(bucket.hold, now + after)
            return rate

    def reward(self, host: str, limits: Limits, step: float) -> float:
        with self.lock:
            bucket = self.hosts.get(host)
            if bucket is None or bucket.rate is None:
                return limits.rps
            rate = min(limits.rps, bucket.rate + step)
            if rate >= limits.rps - EPSILON:
                rate = limits.rps
            bucket.rate = None if rate >= limits.rps else rate
            return rate

    def rate(self, host: str, limits: Limits) -> float:
        with self.lock:
            bucket = self.hosts.get(host)
            return min(bucket.rate or limits.rps, limits.rps) if bucket else limits.rps

    def recent(self, now: float) -> Counter[str]:
        with self.lock:
            latest = request_bucket(now)
            out: Counter[str] = Counter()
            for (bucket, host), count in self.granted.items():
                if latest - bucket < RECENT_BUCKETS:
                    out[host] += count
            return out


class RateLimiter:
    """Turns for every crawler request: `acquire` before, `penalise` after a 429/5xx, `reward` after a success.

    `redis` is anything speaking redis-py (tests use fakeredis, with `lupa` for the scripts), used only
    with `crawler.shared_limits`; None, or that switch off, keeps the buckets in this process. A Redis that fails mid-run is left for this process's buckets
    from then on, once logged — a crawler never stops because its limiter's store went away.
    """

    def __init__(
        self,
        redis: Any | None,
        config: CrawlerConfig | None = None,
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Any] = time.sleep,
    ) -> None:
        self.config = config or wera().crawler
        # 21 Dec: Redis only when several crawler processes share the turns (`crawler.shared_limits`).
        self.redis = redis if self.config.shared_limits else None
        self.clock = clock
        self.sleep = sleep
        self.local = _Local()
        # Hosts this process has seen below their configured rate: only they are sent a `reward`, so a
        # healthy host's success costs no Redis command beyond its turn.
        self._degraded: set[str] = set()
        self._lock = threading.Lock()

    # -- limits ---------------------------------------------------------------------------------

    def limits(self, host: str, vendor: str | None = None) -> Limits:
        """`host`'s rate and burst from `crawler.hosts` — the exact host, else the longest `*.` pattern it
        falls under, else the defaults — and `vendor`'s cap from `crawler.vendor_caps`."""
        cfg = self.config
        found = cfg.hosts.get(host)
        if found is None:
            patterns = [p for p in cfg.hosts if p.startswith("*.") and host.endswith(p[1:])]
            if patterns:
                found = cfg.hosts[max(patterns, key=len)]
        rps = max(found.rps if found else cfg.default_rps, MIN_RPS)
        burst = float(max(found.burst if found else cfg.default_burst, 1))
        cap = cfg.vendor_caps.get(vendor or "", 0.0) if vendor else 0.0
        vendor_rps = max(cap, MIN_RPS) if cap > 0 else 0.0
        return Limits(rps, burst, vendor_rps, max(1.0, vendor_rps) if vendor_rps else 0.0)

    # -- a turn ---------------------------------------------------------------------------------

    def acquire(self, host: str, vendor: str | None = None, *, max_wait: float | None = None) -> bool:
        """Waits for `host`'s turn (and `vendor`'s), and takes it. False, without waiting it out, when the
        turn is further away than `max_wait` (default `crawler.max_wait_seconds`)."""
        if not host:
            return True
        limits = self.limits(host, vendor)
        deadline = self.clock() + (self.config.max_wait_seconds if max_wait is None else max_wait)
        while True:
            now = self.clock()
            wait, rate = self._take(host, vendor, limits, now)
            self._note_rate(host, rate, limits)
            if wait <= 0:
                return True
            if now + wait > deadline:
                return False
            self.sleep(wait)

    def _take(self, host: str, vendor: str | None, limits: Limits, now: float) -> tuple[float, float]:
        if self.redis is not None:
            try:
                wait, rate = _script(self.redis, ACQUIRE)(
                    keys=[f"{HOSTS}{host}", f"{VENDORS}{vendor or '-'}", f"{REQUESTS}{request_bucket(now)}"],
                    args=[
                        repr(now),
                        repr(limits.rps),
                        repr(limits.burst),
                        repr(limits.vendor_rps if vendor else 0.0),
                        repr(limits.vendor_burst),
                        BUCKET_TTL_SECONDS,
                        host,
                        REQUESTS_TTL_SECONDS,
                    ],
                )
                return float(wait), float(rate)
            except Exception:  # noqa: BLE001 — a limiter whose store failed paces in this process
                self._redis_down()
        return self.local.acquire(host, vendor, limits, now)

    # -- AIMD -----------------------------------------------------------------------------------

    def penalise(self, host: str, vendor: str | None = None, *, retry_after: float | None = None) -> float:
        """A 429 or a 5xx from `host`: halve its rate and empty its bucket; with `retry_after`, give it no
        turn until then. Returns the new rate."""
        limits = self.limits(host, vendor)
        floor = max(limits.rps * FLOOR_SHARE, MIN_RPS)
        after = max(float(retry_after or 0.0), 0.0)
        now = self.clock()
        rate = None
        if self.redis is not None:
            try:
                ttl = max(BUCKET_TTL_SECONDS, math.ceil(after) + 60)
                rate = float(
                    _script(self.redis, PENALISE)(
                        keys=[f"{HOSTS}{host}"], args=[repr(now), repr(limits.rps), repr(floor), repr(after), ttl]
                    )
                )
            except Exception:  # noqa: BLE001
                self._redis_down()
        if rate is None:
            rate = self.local.penalise(host, limits, floor, after, now)
        self._note_rate(host, rate, limits)
        logfire.warn(
            "Crawler slowed {host} to {rate:.2f}/s{held}",
            host=host,
            rate=rate,
            held=f", holding {after:.0f}s for its Retry-After" if after else "",
        )
        return rate

    def reward(self, host: str, vendor: str | None = None) -> float:
        """A success from `host`: a step of its rate back, never past the configured one. Free (no Redis
        command) for a host this process hasn't seen slowed."""
        limits = self.limits(host, vendor)
        with self._lock:
            if host not in self._degraded:
                return limits.rps
        rate = None
        if self.redis is not None:
            try:
                rate = float(
                    _script(self.redis, REWARD)(keys=[f"{HOSTS}{host}"], args=[repr(limits.rps), repr(limits.rps * STEP_SHARE)])
                )
            except Exception:  # noqa: BLE001
                self._redis_down()
        if rate is None:
            rate = self.local.reward(host, limits, limits.rps * STEP_SHARE)
        self._note_rate(host, rate, limits)
        return rate

    def rate(self, host: str, vendor: str | None = None) -> float:
        """`host`'s current rate: its configured one, or less after a penalty."""
        limits = self.limits(host, vendor)
        if self.redis is not None:
            try:
                raw = self.redis.hget(f"{HOSTS}{host}", "rate")
                return min(float(raw), limits.rps) if raw is not None else limits.rps
            except Exception:  # noqa: BLE001
                self._redis_down()
        return self.local.rate(host, limits)

    def _note_rate(self, host: str, rate: float, limits: Limits) -> None:
        with self._lock:
            if rate < limits.rps - EPSILON:
                self._degraded.add(host)
            else:
                self._degraded.discard(host)

    def _redis_down(self) -> None:
        if self.redis is None:
            return
        self.redis = None
        logfire.warn("Redis didn't answer the crawler's rate limiter; it paces in this process alone from now on")

    # -- what was sent --------------------------------------------------------------------------

    def recent_requests(self) -> Counter[str]:
        """Turns granted per host in about the last hour, from Redis (every process) or this process."""
        if self.redis is not None:
            return recent_requests(self.redis, self.clock())
        return self.local.recent(self.clock())


def recent_requests(redis: Any, now: float | None = None) -> Counter[str]:
    """Turns granted per host across every crawler process in about the last hour: the current
    ten-minute bucket and the five before it."""
    latest = request_bucket(time.time() if now is None else now)
    out: Counter[str] = Counter()
    for bucket in range(latest - RECENT_BUCKETS + 1, latest + 1):
        try:
            counts = redis.hgetall(f"{REQUESTS}{bucket}") or {}
        except Exception:  # noqa: BLE001 — a status with no counts, not a failed command
            return out
        for host, count in counts.items():
            name = host.decode() if isinstance(host, bytes) else str(host)
            out[name] += int(count)
    return out

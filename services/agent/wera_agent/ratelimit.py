"""15 Dec (M42): a per-account request limit on the agent, behind the web app's own (`apps/web/proxy.ts`).

Defence in depth: the web app limits first, by account and by IP, and only it can reach the agent, so
this only bites if the web app's limit is off or bypassed. Generous by default (`ratelimit.per_minute`
in config/wera.yaml), and it fails open: with no Redis (demo mode, a self-hosted install without one,
Redis down) every request passes.

A sliding window from two fixed ones, as Upstash's own limiter does: this minute's count plus last
minute's, weighted by how much of last minute is still inside the window. Three commands a request
(INCR, EXPIRE, GET) in one round trip, instead of a sorted set's four and its memory per request.
"""

import math
import threading
import time
from typing import Any

import logfire

from .config import wera

WINDOW_SECONDS = 60
PREFIX = "wera:rl:agent:"
# After Redis fails to answer, how long requests pass without asking it (so a dead Redis costs one
# connection timeout a minute, not one per request).
RETRY_SECONDS = 60.0

_down_until = [0.0]
_lock = threading.Lock()


def _client() -> Any | None:
    if time.monotonic() < _down_until[0]:
        return None
    from .errors import ApiError
    from .sources import targets

    try:
        return targets.connect()
    except ApiError:
        _down()
        return None


def _down() -> None:
    with _lock:
        _down_until[0] = time.monotonic() + RETRY_SECONDS


def check(account: str, *, redis: Any | None = None, now: float | None = None) -> int | None:
    """None when `account` may make this request; else the seconds to wait before it may (a 429's
    Retry-After). Counts the request either way."""
    cfg = wera().ratelimit
    if not cfg.enabled or cfg.per_minute <= 0:
        return None
    client = redis if redis is not None else _client()
    if client is None:
        return None
    now = time.time() if now is None else now
    window = int(now // WINDOW_SECONDS)
    current, previous = f"{PREFIX}{account}:{window}", f"{PREFIX}{account}:{window - 1}"
    try:
        pipe = client.pipeline(transaction=False)
        pipe.incr(current)
        pipe.expire(current, WINDOW_SECONDS * 2)
        pipe.get(previous)
        count, _, before = pipe.execute()
    except Exception:  # noqa: BLE001 — fail open: a limiter that can't count lets the request through
        _down()
        logfire.warn("Redis didn't answer; the agent's request limit is off for a minute")
        return None
    elapsed = (now % WINDOW_SECONDS) / WINDOW_SECONDS
    weighted = int(count) + int(before or 0) * (1 - elapsed)
    if weighted <= cfg.per_minute:
        return None
    return max(1, math.ceil(WINDOW_SECONDS * (1 - elapsed)))

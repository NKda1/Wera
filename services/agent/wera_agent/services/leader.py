"""15 Dec (M44): one scheduler runs the jobs, however many are started.

A laptop's `pnpm dev` and the container both start `wera scheduler` against the same Supabase, and
before this both ran every job: two backups, two harvests, every account's inbox read twice. Now each
scheduler process asks Redis for one lock (`SET key owner NX PX ttl`) and renews it every
`RENEW_SECONDS`; only the holder runs jobs (`job_runs.tracked` asks `is_leader`). The others keep their
schedule and wait, saying so once, and take over when the holder stops renewing — within `TTL_MS`.

Without Redis (tests, demo mode, a single `wera serve` with none running) there is nobody to share
with, and every job runs as before.
"""

import os
import socket
import uuid
from typing import Any

import logfire

LOCK_KEY = "wera:scheduler:leader"
RENEW_SECONDS = 30
# Three renewals' worth: one slow Redis round trip doesn't hand the lock over.
TTL_MS = 90_000

# Compare-and-renew, compare-and-delete: only the holder may extend or drop the lock.
_RENEW = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('pexpire', KEYS[1], ARGV[2]) else return 0 end"
_RELEASE = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"


class Leader:
    """One process's claim on the scheduler lock."""

    def __init__(self, redis: Any, *, key: str = LOCK_KEY, ttl_ms: int = TTL_MS, owner: str | None = None) -> None:
        self.redis = redis
        self.key = key
        self.ttl_ms = ttl_ms
        self.owner = owner or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self.held = False
        self._said_waiting = False

    def tick(self) -> bool:
        """Renew the lock if it is ours, else try to take it. A Redis error keeps the last answer: the
        holder keeps running through a blip, a waiter keeps waiting."""
        try:
            renewed = bool(self.redis.eval(_RENEW, 1, self.key, self.owner, self.ttl_ms))
            took = renewed or bool(self.redis.set(self.key, self.owner, nx=True, px=self.ttl_ms))
        except Exception as exc:  # noqa: BLE001 — logged; the state stands
            logfire.warn("Couldn't renew the scheduler lock: {error}", error=type(exc).__name__)
            return self.held
        if took and not self.held:
            logfire.info("This scheduler holds the lock ({owner}) and runs the jobs", owner=self.owner)
            self._said_waiting = False
        if not took:
            if self.held:
                logfire.warn("This scheduler lost the lock; another runs the jobs now")
            if not self._said_waiting:
                holder = self._holder()
                logfire.info("Another scheduler ({holder}) holds the lock; this one waits and runs no jobs", holder=holder or "?")
                self._said_waiting = True
        self.held = took
        return took

    def _holder(self) -> str | None:
        try:
            value = self.redis.get(self.key)
            return str(value) if value else None
        except Exception:  # noqa: BLE001
            return None

    def release(self) -> None:
        """Hand the lock back at shutdown, so a waiting scheduler takes over at once."""
        try:
            self.redis.eval(_RELEASE, 1, self.key, self.owner)
        except Exception:  # noqa: BLE001
            logfire.warn("Couldn't release the scheduler lock; it expires on its own")
        self.held = False


_leader: Leader | None = None


def is_leader() -> bool:
    """Whether this process should run jobs: it holds the lock, or there is no lock to hold."""
    return _leader is None or _leader.held


def current() -> Leader | None:
    return _leader


def install(leader: Leader | None) -> None:
    global _leader
    _leader = leader


def start() -> Leader | None:
    """Take part in the lock if Redis answers (and take it if it is free). None without Redis: then
    this scheduler runs everything, as before."""
    from ..sources import targets

    try:
        redis = targets.connect()
    except Exception:  # noqa: BLE001 — no Redis: one scheduler is assumed
        logfire.info("No Redis for the scheduler lock; this scheduler runs every job")
        install(None)
        return None
    leader = Leader(redis)
    leader.tick()
    install(leader)
    return leader


def stop() -> None:
    global _leader
    if _leader is not None:
        _leader.release()
    _leader = None

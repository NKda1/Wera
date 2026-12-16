"""The crawler process (M32, 8 Dec): workers that claim, fetch, snapshot and release, and an embed loop.

`wera crawler` runs `Crawler.run_forever`: `crawler.concurrency` worker threads, each taking one due
board at a time (`schedule.claim`), fetching it through the watchlist's own fetcher with the
crawler's paced `get` (`ats_feeds.fetch_body(…, get=net.getter(vendor), cache=False)`), writing what
changed (`snapshot.apply`) and setting when it is next due (`schedule.release`) — the snapshot and the
release in one transaction, so a board is either fully recorded or retried when its lease runs out.
Beside them one thread embeds new postings (`embed.embed_batch`) and, hourly, deletes postings closed
more than `retain_closed_days` ago. SIGINT or SIGTERM stops the claiming; each worker finishes the
board it has, and the process exits.

`wera crawl once` runs `Crawler.run_once`: the same workers until nothing is due (or `limit` boards).

The vendor's breaker is the watchlist's (`Guard(redis, "ats-{vendor}")`), so the crawler and a
person's watchlist run leave a failing vendor alone together. The Upstash board cache (`ats:`) is
neither read nor written here; the watchlist keeps it until M34 moves it to the corpus.

Each board is a span; Logfire also gets `wera.crawler.boards` (by outcome: changed, unchanged, failed,
deferred), `wera.crawler.postings` (inserted, updated, reopened, closed) and `wera.crawler.requests`
(by host, from `net`).
"""

import contextlib
import signal
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from typing import Any

import logfire
from sqlalchemy import func, select, text

from ..clock import now_ms
from ..config import CrawlerConfig, wera
from ..db.models import UNEMBEDDED_SQL, PostingRow
from ..db.session import transaction
from ..services import kill
from ..services.companies import record_check
from ..sources import ats_feeds
from ..sources.provider_guard import Guard
from . import embed, schedule, snapshot
from .net import Net, Seen
from .ratelimit import RateLimiter, recent_requests

PRUNE_EVERY_SECONDS = 3600
# How long shutdown waits for a worker to finish its board.
JOIN_SECONDS = 60.0
_UNSET: Any = object()


@cache
def _metrics() -> tuple[Any, Any]:
    """Made on first use, after `logfire.configure()` has run (the gateway's reason, `_metrics`)."""
    return (
        logfire.metric_counter("wera.crawler.boards", unit="1", description="Boards crawled, by outcome"),
        logfire.metric_counter("wera.crawler.postings", unit="1", description="Corpus writes, by action"),
    )


@dataclass
class Tally:
    """What a pass (or the process so far) did, for the CLI's summary and the logs."""

    boards: Counter[str] = field(default_factory=Counter)  # by `schedule` outcome
    postings: Counter[str] = field(default_factory=Counter)  # inserted, updated, reopened, closed
    requests: int = 0
    embedded: int = 0
    pruned: int = 0
    errors: list[str] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def board(self, outcome: str, result: snapshot.Outcome | None, requests: int, error: str | None = None) -> None:
        with self._lock:
            self.boards[outcome] += 1
            self.requests += requests
            if result is not None:
                for action in ("inserted", "updated", "reopened", "closed"):
                    if count := getattr(result, action):
                        self.postings[action] += count
            if error:
                self.errors.append(error)

    def summary(self) -> str:
        crawled = sum(self.boards.values())
        outcomes = ", ".join(f"{n} {o}" for o, n in sorted(self.boards.items())) or "none due"
        writes = ", ".join(f"{n} {a}" for a, n in sorted(self.postings.items())) or "no postings written"
        extra = f"; {self.embedded} embedded" if self.embedded else ""
        return f"{crawled} board(s): {outcomes}. {writes}; {self.requests} request(s){extra}."


class Crawler:
    """One crawler process's workers. `redis` defaults to the shared client (None without one: then the
    rate limiter paces in this process, and the breakers do nothing); tests pass fakeredis or None."""

    def __init__(
        self,
        *,
        config: CrawlerConfig | None = None,
        redis: Any = _UNSET,
        limiter: RateLimiter | None = None,
        net: Net | None = None,
        stop: threading.Event | None = None,
        clock: Callable[[], int] = now_ms,
    ) -> None:
        self.config = config or wera().crawler
        self.redis = ats_feeds.shared_redis() if redis is _UNSET else redis
        self.stop = stop or threading.Event()
        # A wait inside the limiter or a retry ends early on shutdown: `stop.wait` returns as soon as it is set.
        self.limiter = limiter or RateLimiter(self.redis, self.config, sleep=self.stop.wait)
        self.net = net or Net(self.limiter, self.config, sleep=self.stop.wait)
        self.clock = clock
        self.tally = Tally()
        # Claims in this process go one at a time: on Postgres `SKIP LOCKED` already keeps processes apart,
        # and on SQLite (tests, a laptop) two threads' read-then-lease would otherwise take the same board.
        self._claiming = threading.Lock()

    # -- one board ------------------------------------------------------------------------------

    def claim(self) -> schedule.Board | None:
        with self._claiming, transaction() as session:
            boards = schedule.claim(session, now_ms=self.clock(), limit=1, lease_seconds=self.config.lease_seconds)
        return boards[0] if boards else None

    def crawl(self, board: schedule.Board) -> str:
        """Fetch, snapshot and release one claimed board; returns its outcome."""
        seen = Seen()
        result: snapshot.Outcome | None = None
        error: str | None = None
        with logfire.span("crawl {board}", board=board.key, vendor=board.vendor, watched=board.watched) as span:
            # A vendor whose list has no descriptions is asked for the new postings' details only (M33).
            known: set[str] | None = None
            if board.vendor in ats_feeds.DETAIL_VENDORS:
                with transaction() as session:
                    known = snapshot.held_texts(session, board.vendor, board.token)
            got = ats_feeds.fetch_body(
                board.company,
                Guard(self.redis, f"ats-{board.vendor}"),
                get=self.net.getter(board.vendor, seen),
                cache=False,
                known=known,
            )
            now = self.clock()
            with transaction() as session:
                if got.paused or seen.throttled:
                    outcome = schedule.DEFERRED
                elif got.error:
                    outcome, error = schedule.FAILED, got.error
                    record_check(session, board.vendor, board.token, False, None)
                else:
                    try:
                        result = snapshot.apply(
                            session,
                            board.company,
                            got.body,
                            now_ms=now,
                            etag=seen.etag,
                            last_modified=seen.last_modified,
                            known=known,
                        )
                        outcome = schedule.CHANGED if result.changed else schedule.UNCHANGED
                    except snapshot.Unreadable as exc:
                        outcome, error = schedule.FAILED, str(exc)
                        record_check(session, board.vendor, board.token, False, None)
                due = schedule.release(session, board, now_ms=now, outcome=outcome, config=self.config)
            span.set_attributes(
                {
                    "outcome": outcome,
                    "requests": seen.requests,
                    "bytes": seen.bytes,
                    "next_due": due or "",
                    **(
                        {k: getattr(result, k) for k in ("postings", "inserted", "updated", "reopened", "closed")}
                        if result
                        else {}
                    ),
                }
            )
        boards, postings = _metrics()
        boards.add(1, {"outcome": outcome, "vendor": board.vendor})
        if result is not None:
            for action in ("inserted", "updated", "reopened", "closed"):
                if count := getattr(result, action):
                    postings.add(count, {"action": action})
        self.tally.board(outcome, result, seen.requests, error)
        return outcome

    # -- the workers ----------------------------------------------------------------------------

    def _worker(self, budget: "_Budget | None", wait_when_idle: bool) -> None:
        while not self.stop.is_set():
            # 15 Dec (M45): an admin's kill switch (`services.kill`): no board is claimed while it is thrown. A
            # pass ends; `wera crawler` idles and looks again.
            if kill.killed("crawler"):
                if not wait_when_idle:
                    return
                self.stop.wait(self.config.idle_seconds)
                continue
            if budget is not None and not budget.take():
                return
            try:
                board = self.claim()
            except Exception:  # noqa: BLE001 — a database hiccup costs this round, not the process
                logfire.exception("Crawler couldn't claim a board")
                board = None
            if board is None:
                if budget is not None:
                    budget.give_back()
                if not wait_when_idle:
                    return
                self.stop.wait(self.config.idle_seconds)
                continue
            try:
                self.crawl(board)
            except Exception:  # noqa: BLE001 — the lease runs out and the board is tried again
                logfire.exception("Crawler failed on {board}", board=board.key)

    def _threads(self, count: int, budget: "_Budget | None", wait_when_idle: bool) -> list[threading.Thread]:
        return [
            threading.Thread(target=self._worker, args=(budget, wait_when_idle), name=f"crawler-{n}", daemon=True)
            for n in range(max(count, 1))
        ]

    def run_once(self, *, limit: int | None = None, embed_after: bool = False) -> Tally:
        """One pass: the workers take due boards until none is left (or `limit` have been taken)."""
        budget = _Budget(limit) if limit is not None else None
        count = min(self.config.concurrency, limit) if limit is not None else self.config.concurrency
        with logfire.span("crawl pass limit={limit}", limit=limit) as span:
            threads = self._threads(count, budget, wait_when_idle=False)
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            if embed_after:
                self.embed_all()
            span.set_attributes({"boards": sum(self.tally.boards.values()), "requests": self.tally.requests})
        return self.tally

    def embed_all(self, *, max_batches: int = 1000) -> int:
        """Embeds every posting still without vectors, a batch at a time; returns how many."""
        done = 0
        for _ in range(max_batches):
            with transaction() as session:
                n = embed.embed_batch(session, limit=self.config.embed.batch)
            done += n
            if n == 0 or self.stop.is_set():
                break
        self.tally.embedded += done
        return done

    def _embed_loop(self) -> None:
        """Embeds a batch, pauses, and again; hourly, deletes the postings closed long enough ago."""
        pruned_at = float("-inf")
        while not self.stop.is_set():
            if time.monotonic() - pruned_at >= PRUNE_EVERY_SECONDS:
                pruned_at = time.monotonic()
                try:
                    with transaction() as session:
                        self.tally.pruned += snapshot.prune_closed(
                            session, now_ms=self.clock(), days=self.config.retain_closed_days
                        )
                except Exception:  # noqa: BLE001
                    logfire.exception("Crawler couldn't prune closed postings")
            if not self.config.embed.enabled:
                self.stop.wait(self.config.embed.idle_seconds)
                continue
            try:
                with transaction() as session:
                    n = embed.embed_batch(session, limit=self.config.embed.batch)
                self.tally.embedded += n
            except Exception:  # noqa: BLE001 — a model that won't load leaves the postings for the next try
                logfire.exception("Crawler couldn't embed postings")
                n = 0
            self.stop.wait(self.config.embed.pause_seconds if n else self.config.embed.idle_seconds)

    def run_forever(self) -> Tally:
        """`wera crawler`: the workers and the embed loop until SIGINT, SIGTERM or `stop`."""
        previous = {}
        for sig in (signal.SIGINT, signal.SIGTERM):
            # Not the main thread (a test): then only `stop` ends it.
            with contextlib.suppress(ValueError, OSError):
                previous[sig] = signal.signal(sig, lambda *_: self.stop.set())
        threads = self._threads(self.config.concurrency, None, wait_when_idle=True)
        threads.append(threading.Thread(target=self._embed_loop, name="crawler-embed", daemon=True))
        logfire.info(
            "Crawler running: {workers} worker(s), boards every {low}–{high}h",
            workers=self.config.concurrency,
            low=self.config.refresh.min_hours,
            high=self.config.refresh.max_hours,
        )
        for thread in threads:
            thread.start()
        try:
            while not self.stop.wait(1.0):
                pass
        finally:
            self.stop.set()
            for thread in threads:
                thread.join(JOIN_SECONDS)
            for sig, handler in previous.items():
                with contextlib.suppress(ValueError, OSError):
                    signal.signal(sig, handler)
            logfire.info("Crawler stopped: {summary}", summary=self.tally.summary())
        return self.tally


class _Budget:
    """How many boards a pass may still take, shared by its workers."""

    def __init__(self, limit: int) -> None:
        self.left = max(limit, 0)
        self.lock = threading.Lock()

    def take(self) -> bool:
        with self.lock:
            if self.left <= 0:
                return False
            self.left -= 1
            return True

    def give_back(self) -> None:
        with self.lock:
            self.left += 1


def status(*, redis: Any | None, now: int | None = None) -> dict[str, Any]:
    """For `wera crawl status`: boards enabled, due, leased and never crawled; postings open, closed and
    still without vectors; and turns granted per host in about the last hour (None without Redis)."""
    at = now_ms() if now is None else now
    with transaction() as session:
        boards = schedule.counts(session, now_ms=at)

        def count(*where) -> int:  # noqa: ANN002
            return int(session.scalar(select(func.count()).select_from(PostingRow).where(*where)) or 0)

        postings = {
            "open": count(PostingRow.closed_at.is_(None)),
            "closed": count(PostingRow.closed_at.is_not(None)),
            "unembedded": count(text(UNEMBEDDED_SQL)),
        }
    return {"boards": boards, "postings": postings, "requests": recent_requests(redis) if redis is not None else None}

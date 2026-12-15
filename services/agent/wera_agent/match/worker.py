"""`wera worker` (M34, 9 Dec): threads that claim accounts from `match_queue` and match each against the corpus.

Each thread takes one due account at a time (`queue.claim`, `SKIP LOCKED` on Postgres), works for it,
and sets when it is next due (`queue.release`). What the work is depends on why the account is due:

* **the morning's pass** (`scheduled`, queued by the 06:30 `_run_channels` in place of looping over the
  accounts): the account's watchlist run, exactly as a person's would be — an `intake_runs` row,
  progress, the organisations read, discovery when it is due — with `from_watchlist` reading the corpus;
* **a pass between** (every `matcher.every_hours`, or when new postings have arrived): a quiet pass,
  `run.run_account` — the new matches judged and saved, a few scored, closed jobs closed — with no row.

Only an account in corpus mode, with the daily intake switched on, is worked for; any other is released
as skipped. One whose own run is going (`RUN_ACTIVE`) comes round again in a few minutes. On SQLite one
thread works, whatever `matcher.workers` says: the database has one writer.

**Database connections.** A pass holds a connection only inside its own short transactions, except while
a job is scored: `fit.score` checks the weekly budget and records the call through the job's session, so
that connection waits with the model. Releasing it means the gateway opening its own transactions for
the budget read and the `llm_calls` write; until then, connections at peak are `matcher.workers` ×
`scoring_workers`, which the pool size has to allow.
"""

import contextlib
import signal
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

import logfire

from ..clock import now_ms
from ..config import MatcherConfig, wera
from ..db.session import engine, transaction
from ..errors import ApiError
from ..tenancy import acting_for
from . import queue
from . import run as matching

JOIN_SECONDS = 120.0


@dataclass
class Tally:
    """What the worker did, for the CLI's summary and the logs."""

    outcomes: Counter[str] = field(default_factory=Counter)
    errors: list[str] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, outcome: str, error: str | None = None) -> None:
        with self._lock:
            self.outcomes[outcome] += 1
            if error:
                self.errors.append(error)

    def summary(self) -> str:
        done = ", ".join(f"{n} {o}" for o, n in sorted(self.outcomes.items())) or "none due"
        return f"{sum(self.outcomes.values())} account(s): {done}."


class Worker:
    """One `wera worker` process's threads. `work` is what a claimed account's pass is (tests replace it)."""

    def __init__(
        self,
        *,
        config: MatcherConfig | None = None,
        stop: threading.Event | None = None,
        clock: Callable[[], int] = now_ms,
    ) -> None:
        self.config = config or wera().matcher
        self.stop = stop or threading.Event()
        self.clock = clock
        self.tally = Tally()
        # Claims in this process go one at a time: on Postgres `SKIP LOCKED` already keeps processes apart,
        # and on SQLite two threads' read-then-lease would otherwise take the same account.
        self._claiming = threading.Lock()

    @property
    def threads(self) -> int:
        return 1 if engine().dialect.name == "sqlite" else max(1, self.config.workers)

    def claim(self) -> queue.Claim | None:
        with self._claiming, transaction() as session:
            claims = queue.claim(session, now_ms=self.clock(), limit=1, config=self.config)
        return claims[0] if claims else None

    def work(self, claim: queue.Claim) -> tuple[str, str | None]:
        """The claimed account's pass; returns `(outcome, error)`."""
        from ..services.accounts import scheduled_for

        with acting_for(claim.account):
            with transaction(claim.account) as session:
                mode = matching.mode_for(session)
            if mode != matching.CORPUS or not scheduled_for(claim.account, "scheduledIntake"):
                return queue.SKIPPED, None
            try:
                if claim.scheduled:
                    _watchlist_run()
                else:
                    passed = matching.run_account(now=self.clock())
                    if passed.skipped:
                        return queue.SKIPPED, None
            except ApiError as exc:
                if exc.code == "RUN_ACTIVE":
                    return queue.BUSY, None
                if exc.code == "NO_CHANNELS":
                    return queue.SKIPPED, None
                logfire.exception("Matching failed for an account")
                return queue.FAILED, f"{exc.code}: {exc.message}"
            except Exception as exc:  # noqa: BLE001 — recorded on the account's row, never raised
                logfire.exception("Matching failed for an account")
                return queue.FAILED, type(exc).__name__
            finally:
                from ..llm.gateway import flush_unrecorded

                flush_unrecorded()
        return queue.DONE, None

    def one(self, claim: queue.Claim) -> str:
        """Work for one claimed account and release it."""
        with logfire.span("match account", scheduled=claim.scheduled, attempts=claim.attempts) as span:
            outcome, error = self.work(claim)
            with transaction() as session:
                due = queue.release(session, claim, now_ms=self.clock(), outcome=outcome, config=self.config, error=error)
            span.set_attributes({"outcome": outcome, "next_due": due or ""})
        self.tally.add(outcome, error)
        return outcome

    def _loop(self, budget: "_Budget | None", wait_when_idle: bool) -> None:
        while not self.stop.is_set():
            if budget is not None and not budget.take():
                return
            try:
                claim = self.claim()
            except Exception:  # noqa: BLE001 — a database hiccup costs this round, not the process
                logfire.exception("The matcher couldn't claim an account")
                claim = None
            if claim is None:
                if budget is not None:
                    budget.give_back()
                if not wait_when_idle:
                    return
                self.stop.wait(self.config.idle_seconds)
                continue
            try:
                self.one(claim)
            except Exception:  # noqa: BLE001 — the lease runs out and the account is tried again
                logfire.exception("The matcher failed on an account")

    def _threads(self, budget: "_Budget | None", wait_when_idle: bool) -> list[threading.Thread]:
        count = self.threads if budget is None else min(self.threads, max(budget.left, 1))
        return [
            threading.Thread(target=self._loop, args=(budget, wait_when_idle), name=f"matcher-{n}", daemon=True)
            for n in range(count)
        ]

    def run_once(self, *, limit: int | None = None) -> Tally:
        """`wera worker --once`: the due accounts (or `limit` of them), then stop."""
        budget = _Budget(limit) if limit is not None else None
        threads = self._threads(budget, wait_when_idle=False)
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return self.tally

    def run_forever(self) -> Tally:
        """`wera worker`: until SIGINT, SIGTERM or `stop`."""
        previous = {}
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(ValueError, OSError):  # not the main thread (a test): only `stop` ends it
                previous[sig] = signal.signal(sig, lambda *_: self.stop.set())
        threads = self._threads(None, wait_when_idle=True)
        logfire.info("Matcher worker running: {threads} thread(s)", threads=len(threads))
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
            logfire.info("Matcher worker stopped: {summary}", summary=self.tally.summary())
        return self.tally


def _watchlist_run() -> None:
    """The morning's watchlist pass for the account in context: a watchlist run, as the scheduler's was."""
    from ..graphs import intake
    from ..services.store import Store
    from ..sources.provider_guard import scheduled_run

    with transaction() as session:
        ids = Store(session).start_runs(["watchlist"], scheduled=True)
    with scheduled_run():
        intake.run(["watchlist"], ids)


class _Budget:
    """How many accounts a `--once` pass may still take, shared by its threads."""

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

"""Which board is next (M32, 8 Dec): a work queue on `companies.next_due_at`, in the database itself.

A board is due when its `next_due_at` has passed — or is null, a board no crawl has seen yet — and
no worker holds its lease. `claim` takes the next few with `SELECT … FOR UPDATE SKIP LOCKED`, so two
workers (or two crawler processes) asking at once get different boards and neither waits for the
other, and stamps each with `lease_until` before its transaction commits. The fetch then happens
outside any transaction: the lease, not a lock, keeps the board to its worker, and a worker that
dies simply lets the lease run out. Durable and free: no Redis polling, nothing lost on a restart.

Watched boards — in anyone's `account_watches` — go first, then the longest overdue.

`release` sets the next due time. A board's `change_rate` is an EWMA of "did this read change
anything?", and the interval runs from `refresh.max_hours` for a board that never changes down to
`refresh.min_hours` for one that changes every read, on a log scale, with a tenth's jitter so boards
read together drift apart. A failed read backs off (doubling from the shortest interval), and a board
held back — the vendor's breaker, or no turn from the rate limiter — comes round again in minutes.

On SQLite `FOR UPDATE SKIP LOCKED` is left out by the dialect, which is fine for one test process.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from ..clock import iso
from ..config import Company, CrawlerConfig, CrawlerRefresh
from ..db.models import AccountWatchRow, CompanyRow
from ..sources import ats_feeds

# How a board's read went, which decides when it is next due.
CHANGED = "changed"
UNCHANGED = "unchanged"
FAILED = "failed"
DEFERRED = "deferred"  # held back by the vendor's breaker or the rate limiter: not the board's fault
OUTCOMES = (CHANGED, UNCHANGED, FAILED, DEFERRED)

# The EWMA's weight on the newest read, and where a board no crawl has seen starts.
ALPHA = 0.3
START_RATE = 0.5
# A board held back is tried again after about this long.
DEFER_MINUTES = 15
# A read's interval is moved by up to this share either way, so boards read together drift apart.
JITTER = 0.1
# Failures double the shortest interval this many times at most (then `max_hours` caps it anyway).
MAX_DOUBLINGS = 6
HOUR_MS = 3_600_000


@dataclass(frozen=True)
class Board:
    """One claimed board: what its worker needs, read before the claim's transaction ends."""

    vendor: str
    token: str
    name: str
    watched: bool
    change_rate: float | None
    consecutive_failures: int

    @property
    def key(self) -> str:
        return f"{self.vendor}:{self.token}"

    @property
    def company(self) -> Company:
        # Not validated: a vendor the `Company` literal doesn't list yet still reaches `fetch_body`, which
        # refuses it as a failure rather than this raising inside a worker.
        return Company.model_construct(name=self.name, vendor=self.vendor, token=self.token, enabled=True, pinned=False)


def crawlable_vendors() -> list[str]:
    """The vendors the crawler may read: those with a parser, and not switched off or gated (M33's
    `ats_vendors` switches, read at each claim so a change needs no restart)."""
    return sorted(v for v in ats_feeds.PARSERS if ats_feeds.vendor_allowed(v))


def _watched():  # noqa: ANN202 — a SQL expression
    return exists().where(AccountWatchRow.vendor == CompanyRow.vendor, AccountWatchRow.token == CompanyRow.token)


def _due(now: str):  # noqa: ANN202 — a SQL expression
    return (
        CompanyRow.enabled.is_(True),
        CompanyRow.vendor.in_(crawlable_vendors()),
        or_(CompanyRow.next_due_at.is_(None), CompanyRow.next_due_at <= now),
        or_(CompanyRow.lease_until.is_(None), CompanyRow.lease_until <= now),
    )


def claim(session: Session, *, now_ms: int, limit: int, lease_seconds: int) -> list[Board]:
    """Up to `limit` due boards, watched first then longest overdue, each leased for `lease_seconds`.

    The caller commits: the rows stay locked (`SKIP LOCKED` for everyone else) until it does, and the
    lease keeps them after. Reads every account's watches, so it runs unscoped."""
    if limit <= 0:
        return []
    now = iso(now_ms)
    watched = _watched()
    rows = session.execute(
        select(CompanyRow, watched.label("watched"))
        .where(*_due(now))
        .order_by(watched.desc(), CompanyRow.next_due_at.asc().nulls_first(), CompanyRow.vendor, CompanyRow.token)
        .limit(limit)
        .with_for_update(skip_locked=True, of=CompanyRow)
        .execution_options(all_accounts=True)
    ).all()
    until = iso(now_ms + lease_seconds * 1000)
    boards = []
    for row, is_watched in rows:
        row.lease_until = until
        boards.append(
            Board(
                vendor=row.vendor,
                token=row.token,
                name=row.name,
                watched=bool(is_watched),
                change_rate=row.change_rate,
                consecutive_failures=row.consecutive_failures or 0,
            )
        )
    session.flush()
    return boards


def next_rate(previous: float | None, changed: bool) -> float:
    """The EWMA of "did this read change anything?", after one more read."""
    start = START_RATE if previous is None else min(max(previous, 0.0), 1.0)
    return (1 - ALPHA) * start + ALPHA * (1.0 if changed else 0.0)


def interval_hours(change_rate: float | None, refresh: CrawlerRefresh) -> float:
    """Hours to the next read: `max_hours` for a board that never changes, `min_hours` for one that
    changes on every read, geometric in between, and always inside the two."""
    low, high = sorted((max(refresh.min_hours, 0.01), max(refresh.max_hours, 0.01)))
    rate = START_RATE if change_rate is None else min(max(change_rate, 0.0), 1.0)
    return min(high, max(low, high * (low / high) ** rate))


def failure_hours(failures: int, refresh: CrawlerRefresh) -> float:
    """Hours to the next try after a failed read: the shortest interval, doubled per failure, capped."""
    low, high = sorted((max(refresh.min_hours, 0.01), max(refresh.max_hours, 0.01)))
    return min(high, low * 2 ** min(max(failures, 1), MAX_DOUBLINGS))


def release(
    session: Session,
    board: Board,
    *,
    now_ms: int,
    outcome: str,
    config: CrawlerConfig,
    rand: Callable[[], float] = random.random,
) -> str | None:
    """Ends `board`'s lease and sets when it is next due, by how its read went. Returns that time
    (None when the board is gone). `outcome` is one of `OUTCOMES`."""
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown crawl outcome {outcome!r}")
    row = session.get(CompanyRow, (board.vendor, board.token))
    if row is None:
        return None
    spread = 1 + JITTER * (2 * rand() - 1)
    if outcome == DEFERRED:
        wait_ms = DEFER_MINUTES * 60_000 * spread
    elif outcome == FAILED:
        wait_ms = failure_hours(row.consecutive_failures or 1, config.refresh) * HOUR_MS * spread
    else:
        row.change_rate = next_rate(row.change_rate, outcome == CHANGED)
        wait_ms = interval_hours(row.change_rate, config.refresh) * HOUR_MS * spread
    row.next_due_at = iso(now_ms + int(wait_ms))
    row.lease_until = None
    session.flush()
    return row.next_due_at


def counts(session: Session, *, now_ms: int) -> dict[str, int]:
    """Boards for `wera crawl status`: enabled, due now, leased, and never read by the crawler."""
    now = iso(now_ms)

    def count(*where) -> int:  # noqa: ANN002
        return int(session.scalar(select(func.count()).select_from(CompanyRow).where(*where)) or 0)

    return {
        "enabled": count(CompanyRow.enabled.is_(True)),
        "due": count(*_due(now)),
        "leased": count(CompanyRow.lease_until.is_not(None), CompanyRow.lease_until > now),
        "never": count(CompanyRow.enabled.is_(True), CompanyRow.next_due_at.is_(None)),
    }

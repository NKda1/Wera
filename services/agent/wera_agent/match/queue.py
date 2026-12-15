"""Who is matched next (M34, 9 Dec): `match_queue`, a work queue in the database, as the crawler's boards are.

An account is due when its `due_at` has passed — the morning's watchlist pass sets it to now
(`enqueue`) — or when the corpus has postings past its watermark and `matcher.new_postings_minutes`
have gone by since a worker last had it (and it isn't failing). `claim` takes the next few with
`SELECT … FOR UPDATE SKIP LOCKED`, so two workers asking at once get different accounts, and leases
each before its transaction commits; the pass then runs outside any transaction, the lease keeping the account to its worker, and
a worker that dies lets the lease run out. Accounts the morning asked for go first, then the longest
overdue.

`release` sets when the account is next due: `every_hours` after a pass (with a tenth's jitter, so
accounts matched together drift apart), a few minutes when it was busy (a person's own run was going),
and after a failure `retry_minutes`, doubled per failure in a row, up to `every_hours`.

The row also keeps the account's watermark (`advance`, `reset`): the last `(changed_at, id)` whose
matches are saved. On SQLite `FOR UPDATE SKIP LOCKED` is left out by the dialect, which is fine for one
test process.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..clock import iso
from ..config import MatcherConfig
from ..db.models import MatchQueueRow, PostingRow
from .percolate import Mark

# How an account's pass went, which decides when it is next due.
DONE = "done"
SKIPPED = "skipped"  # not in corpus mode, or nothing to do for it (its watchlist off, no schedule)
BUSY = "busy"  # a run of its own was going: tried again in a few minutes, not counted as a failure
FAILED = "failed"
OUTCOMES = (DONE, SKIPPED, BUSY, FAILED)

JITTER = 0.1
MAX_DOUBLINGS = 8
HOUR_MS = 3_600_000
MINUTE_MS = 60_000


@dataclass(frozen=True)
class Claim:
    """One claimed account: what its worker needs, read before the claim's transaction ends."""

    account: str
    scheduled: bool
    attempts: int


def _insert(session: Session):  # noqa: ANN202 — an INSERT statement
    """An INSERT that leaves an account already queued alone: two writers can't queue it twice."""
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:  # pragma: no cover — WERA runs on these two
        from sqlalchemy import insert

        return insert(MatchQueueRow)
    return insert(MatchQueueRow).on_conflict_do_nothing(index_elements=["account"])


def ensure(session: Session, account: str, *, now_ms: int, due_ms: int | None = None) -> MatchQueueRow:
    """The account's row, made (due at `due_ms`, default now) when it has none."""
    session.execute(
        _insert(session),
        [{"account": account, "due_at": iso(now_ms if due_ms is None else due_ms), "attempts": 0, "scheduled": False}],
    )
    row = session.get(MatchQueueRow, account, populate_existing=True)
    assert row is not None  # just inserted, or already there
    return row


def enqueue(session: Session, accounts: list[str], *, now_ms: int, scheduled: bool = True) -> int:
    """Makes each account due now. `scheduled`: the morning's watchlist pass asked, so its pass runs
    as a watchlist run (`worker`). Returns how many were queued."""
    for account in accounts:
        row = ensure(session, account, now_ms=now_ms)
        row.due_at = min(row.due_at, iso(now_ms))
        row.scheduled = row.scheduled or scheduled
    session.flush()
    return len(accounts)


def watermark(session: Session, account: str) -> Mark | None:
    row = session.get(MatchQueueRow, account)
    if row is None or row.watermark_at is None or row.watermark_id is None:
        return None
    return Mark(row.watermark_at, row.watermark_id)


def advance(session: Session, account: str, mark: Mark | None, *, now_ms: int, every_hours: float) -> None:
    """Moves the account's watermark on to `mark` — never back — and records the pass. Called only once
    what the pass found is saved, in the same transaction as the last of it."""
    row = ensure(session, account, now_ms=now_ms, due_ms=now_ms + int(every_hours * HOUR_MS))
    if mark is not None and (
        row.watermark_at is None or row.watermark_id is None or Mark(row.watermark_at, row.watermark_id) < mark
    ):
        row.watermark_at, row.watermark_id = mark.at, mark.id
    row.matched_at = iso(now_ms)
    session.flush()


def reset(session: Session, account: str) -> None:
    """Forgets the account's watermark, so its next pass matches the whole corpus: what the profile
    asks for changed, and postings it passed over may suit it now."""
    row = session.get(MatchQueueRow, account)
    if row is not None:
        row.watermark_at, row.watermark_id = None, None
        session.flush()


def latest_change(session: Session) -> str | None:
    """The corpus's newest `changed_at`, read from its `(changed_at, id)` index."""
    return session.scalar(select(func.max(PostingRow.changed_at)))


def _due(now_ms: int, latest: str | None, config: MatcherConfig):  # noqa: ANN202 — SQL expressions
    now = iso(now_ms)
    due = MatchQueueRow.due_at <= now
    if latest is not None:
        quiet = iso(now_ms - config.new_postings_minutes * MINUTE_MS)
        behind = or_(MatchQueueRow.watermark_at.is_(None), MatchQueueRow.watermark_at < latest)
        rested = or_(MatchQueueRow.matched_at.is_(None), MatchQueueRow.matched_at <= quiet)
        # Not a failing account: its backoff stands, new postings or not.
        due = or_(due, and_(behind, rested, MatchQueueRow.attempts == 0))
    return (due, or_(MatchQueueRow.lease_until.is_(None), MatchQueueRow.lease_until <= now))


def claim(session: Session, *, now_ms: int, limit: int, config: MatcherConfig) -> list[Claim]:
    """Up to `limit` due accounts, the morning's first then the longest overdue, each leased for
    `config.lease_seconds`. The caller commits: the rows stay locked (`SKIP LOCKED` for everyone else)
    until it does, and the lease keeps them after."""
    if limit <= 0:
        return []
    latest = latest_change(session)
    rows = session.scalars(
        select(MatchQueueRow)
        .where(*_due(now_ms, latest, config))
        .order_by(MatchQueueRow.scheduled.desc(), MatchQueueRow.due_at.asc(), MatchQueueRow.account)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    until = iso(now_ms + config.lease_seconds * 1000)
    claims = []
    for row in rows:
        row.lease_until = until
        claims.append(Claim(account=row.account, scheduled=bool(row.scheduled), attempts=row.attempts or 0))
    session.flush()
    return claims


def release(
    session: Session,
    claim: Claim,
    *,
    now_ms: int,
    outcome: str,
    config: MatcherConfig,
    error: str | None = None,
    rand: Callable[[], float] = random.random,
) -> str | None:
    """Ends the account's lease and sets when it is next due, by how its pass went. Returns that time."""
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown match outcome {outcome!r}")
    row = session.get(MatchQueueRow, claim.account, populate_existing=True)
    if row is None:
        return None
    spread = 1 + JITTER * (2 * rand() - 1)
    every_ms = config.every_hours * HOUR_MS
    if outcome == BUSY:
        wait_ms = config.retry_minutes * MINUTE_MS * spread
    elif outcome == FAILED:
        row.attempts = (row.attempts or 0) + 1
        row.last_error = (error or "failed")[:300]
        wait_ms = min(every_ms, config.retry_minutes * MINUTE_MS * 2 ** min(row.attempts - 1, MAX_DOUBLINGS)) * spread
    else:
        row.attempts, row.last_error, row.scheduled = 0, None, False
        wait_ms = every_ms * spread
    # Whatever the outcome: new postings bring it round no sooner than `new_postings_minutes` after this,
    # so an account whose own run is going isn't claimed again and again meanwhile.
    row.matched_at = iso(now_ms)
    row.due_at = iso(now_ms + int(wait_ms))
    row.lease_until = None
    session.flush()
    return row.due_at


def counts(session: Session, *, now_ms: int, config: MatcherConfig) -> dict[str, int]:
    """Accounts for `wera match status`: queued, due now, leased, failing, and never matched."""
    now = iso(now_ms)

    def count(*where) -> int:  # noqa: ANN002
        return int(session.scalar(select(func.count()).select_from(MatchQueueRow).where(*where)) or 0)

    return {
        "queued": count(),
        "due": count(*_due(now_ms, latest_change(session), config)),
        "leased": count(MatchQueueRow.lease_until.is_not(None), MatchQueueRow.lease_until > now),
        "failing": count(MatchQueueRow.attempts > 0),
        "never": count(MatchQueueRow.watermark_at.is_(None)),
    }

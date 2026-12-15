"""One account against the corpus (M34, 9 Dec): its matches read, judged, saved, and its watermark moved.

**The mode.** `matcher.mode` is the platform's (`legacy`, `shadow` or `corpus`), and an account's own
(`matcherMode` in its `kv`, `wera match mode`) wins, so one account can go first.

**A pass** (`collect`, then `intake.judge`): the account's candidates past its watermark
(`percolate`), read as the jobs the watchlist would have read from the boards just now
(`snapshot.job_of`, stamped as seen now), collapsed as a watchlist run collapses them, and judged by
`judge` with `filters.apply` unchanged — but saving only what it keeps and the near misses
(`keep_hidden=False`); every other hidden posting stays in the corpus, where it already is. Each
saved job carries its `posting_id`. Then the jobs whose posting has closed are closed (ATS-03, from
the corpus: a posting closes only after a complete snapshot of a board that answered), and only then,
with all of that saved, does the watermark move on. A pass that fails leaves it where it was, and the
next pass reads the same postings again — which `upsert_jobs` makes harmless.

Where a pass runs: `intake.from_watchlist` reads the matches in corpus mode, so a person's "Run search"
and the morning's watchlist pass are the watchlist runs they always were (`intake_runs`, progress, the
run's log); between those, `wera worker` runs quiet passes (`run_account`) with no run row.

**A change of titles or places** (`rematch`, from `Store.refilter_where`): the whole corpus matched
again for the new profile, in the request — the percolator reads titles, not jobs, so this is cheap —
and what it now keeps saved or brought back from hiding.
"""

import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import logfire
from sqlalchemy import select

from ..clock import iso, now_ms
from ..config import wera
from ..db.models import AccountWatchRow, JobRow, PostingRow
from ..db.session import account_of, transaction
from ..domain import dedupe, filters
from ..schemas.jobs import Job
from ..schemas.profile import SearchProfile
from . import percolate, queue
from .percolate import Mark

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from ..services.store import Store

MODES = ("legacy", "shadow", "corpus")
LEGACY, SHADOW, CORPUS = MODES
# The account's own mode, in its `kv`, over `matcher.mode`.
MODE_KEY = "matcherMode"
# Rows read per `IN (…)`.
CHUNK = 500
# A stored job in one of these is left alone by a pass: a person's decision, or a vacancy already over.
SETTLED = ("in_application", "closed", "archived")


def mode_for(session: "Session") -> str:
    """The account's matcher mode: its own, when it has set one, else `matcher.mode`."""
    from ..services.store import get_kv

    own = get_kv(session, MODE_KEY)
    return own if own in MODES else wera().matcher.mode


def set_mode(session: "Session", mode: str | None) -> None:
    """Sets the account's own mode, or with None takes it away (the platform's applies again)."""
    from ..services.store import set_kv

    if mode is not None and mode not in MODES:
        raise ValueError(f"unknown matcher mode {mode!r}; one of {', '.join(MODES)}")
    set_kv(session, MODE_KEY, mode)


def is_near_miss(job: Job) -> bool:
    """A hidden job the account keeps: one the filters call a near miss (`filters.NEAR_MISS`). A plain
    title mismatch, a place or an age is not — those stay in the corpus."""
    return bool(job.hidden_reason) and job.hidden_reason.startswith(filters.NEAR_MISS)  # type: ignore[union-attr]


def watched_boards(session: "Session") -> frozenset[tuple[str, str]]:
    """The boards the account watches, as `(vendor, token)`."""
    return frozenset((vendor, token) for vendor, token in session.execute(select(AccountWatchRow.vendor, AccountWatchRow.token)))


@dataclass
class Matched:
    """One pass's read of the corpus for one account: its candidates as jobs, and where it got to."""

    jobs: list[Job] = field(default_factory=list)
    # Job id and dedupe key → posting id, for `upsert_jobs`: a merged job keeps one of the two.
    posting_ids: dict[str, int] = field(default_factory=dict)
    watched: frozenset[str] = frozenset()  # "vendor:token"
    mark: Mark | None = None
    read: int = 0
    full: bool = False
    took_ms: int = 0

    def prefer(self, job: Job) -> bool:
        """The ranking boost: a job on a board the account watches is scored first."""
        return job.ats is not None and f"{job.ats.vendor}:{job.ats.board_token}" in self.watched


def as_read(job: Job, now: int) -> Job:
    """A posting as the watchlist would have read it from its board just now (`normalise.from_feed`):
    seen now, by the watchlist, and judged by nobody yet."""
    stamp = iso(now)
    job.status, job.hidden_reason = "new", None
    job.first_seen = job.last_seen = stamp
    for source in job.sources:
        source.seen_at = stamp
    return job


def load(session: "Session", ids: list[int], now: int) -> list[tuple[int, Job]]:
    """Postings as jobs, description included (`snapshot.job_of`), in the order asked."""
    from ..crawler.snapshot import job_of

    rows: dict[int, PostingRow] = {}
    for start in range(0, len(ids), CHUNK):
        for row in session.scalars(select(PostingRow).where(PostingRow.id.in_(ids[start : start + CHUNK]))):
            rows[row.id] = row
    out: list[tuple[int, Job]] = []
    for posting_id in ids:
        row = rows.get(posting_id)
        if row is None:
            continue
        try:
            out.append((posting_id, as_read(job_of(row), now)))
        except ValueError:
            logfire.warn("Posting {posting_id} doesn't read as a job; left out of the match", posting_id=posting_id)
    return out


def collect(session: "Session", profile: SearchProfile, now: int, *, full: bool = False) -> Matched:
    """The account's candidates past its watermark (all of the open corpus with `full`), as jobs."""
    started = time.monotonic()
    account = account_of(session)
    since = None if full else queue.watermark(session, account)
    watched = watched_boards(session)
    found = percolate.percolate(session, [percolate.Account(account, profile, watched, since)], now=now)
    out = Matched(watched=frozenset(f"{v}:{t}" for v, t in watched), mark=found.mark, read=found.read, full=full)
    for posting_id, job in load(session, found.candidates.get(account, []), now):
        out.jobs.append(job)
        out.posting_ids[job.id] = posting_id
        out.posting_ids.setdefault(job.dedupe_key, posting_id)
    out.took_ms = int((time.monotonic() - started) * 1000)
    return out


def advance(session: "Session", mark: Mark | None, now: int) -> None:
    """The account's watermark on to `mark`, in the transaction that saves the last of the pass."""
    queue.advance(session, account_of(session), mark, now_ms=now, every_hours=wera().matcher.every_hours)


def closed_job_ids(session: "Session") -> list[str]:
    """ATS-03 from the corpus: the account's jobs whose posting has closed — by `posting_id`, or for a job
    saved before there was one, by its key (a posting's key is the job's `dedupe_key`)."""
    open_job = JobRow.status.not_in(SETTLED)
    by_id = (
        select(JobRow.id).join(PostingRow, PostingRow.id == JobRow.posting_id).where(open_job, PostingRow.closed_at.is_not(None))
    )
    by_key = (
        select(JobRow.id)
        .join(PostingRow, PostingRow.key == JobRow.dedupe_key)
        .where(open_job, JobRow.posting_id.is_(None), PostingRow.closed_at.is_not(None))
    )
    return sorted({*session.scalars(by_id).all(), *session.scalars(by_key).all()})


@dataclass
class PassSummary:
    """What a quiet pass did, for the worker's log."""

    read: int = 0
    candidates: int = 0
    kept: int = 0
    saved: int = 0
    new: int = 0
    scored: int = 0
    closed: int = 0
    skipped: str | None = None
    errors: list[tuple[str, str]] = field(default_factory=list)


def run_account(*, now: int | None = None) -> PassSummary:
    """A quiet pass for the account in context (`wera worker`, between the morning's watchlist runs): its
    new matches judged and saved, at most `matcher.refresh_scores` of what waits scored, its closed jobs
    closed, then its watermark moved on. No run row: nobody asked for this one."""
    from ..graphs import intake
    from ..services.store import Store

    at = now if now is not None else now_ms()
    summary = PassSummary()
    with transaction() as session:
        profile = Store(session, at).get_profile()
        if not profile.channels.watchlist:
            summary.skipped = "the watchlist is off in the search profile"
            return summary
        matched = collect(session, profile, at)
    summary.read, summary.candidates = matched.read, len(matched.jobs)
    jobs = dedupe.collapse(matched.jobs)
    if jobs:
        judged = intake.judge(
            jobs,
            now=at,
            limit=wera().matcher.refresh_scores,
            keep_hidden=False,
            posting_ids=matched.posting_ids,
            prefer=matched.prefer,
        )
        summary.new, summary.scored, summary.errors = len(judged.new_ids), judged.scored, judged.errors
        summary.kept = len(jobs) - judged.hidden
    with transaction() as session:
        summary.closed = Store(session, at).close_jobs(closed_job_ids(session))
        advance(session, matched.mark, at)
    logfire.info(
        "Matched against the corpus: {read} read, {candidates} candidate(s), {new} new, {closed} closed",
        read=summary.read,
        candidates=summary.candidates,
        new=summary.new,
        closed=summary.closed,
        scored=summary.scored,
    )
    return summary


def rematch(store: "Store", profile: SearchProfile) -> int:
    """The whole open corpus matched again for a changed profile, inside the save (`refilter_where`):
    what it now keeps or calls a near miss is saved, a saved job the filters hid that they now keep comes
    back (with `refilter_hidden`'s own checks), and the watermark moves to where the read got. Returns
    how many jobs came onto the list."""
    session, now = store.s, store.now
    matched = collect(session, profile, now, full=True)
    kept, hidden = filters.apply(matched.jobs, profile, now)
    wanted = [*kept, *(j for j in hidden if is_near_miss(j))]
    shown = 0
    if wanted:
        verdicts = {id(j): j.hidden_reason for j in wanted}
        saved, new_ids = store.upsert_jobs(wanted, posting_ids=matched.posting_ids)
        kept_ids = {id(j) for j in kept}
        rows = {r.id: r for r in store._job_rows([s.id for s in saved if s.id not in new_ids])}
        for incoming, stored in zip(wanted, saved, strict=True):
            if stored.id in new_ids:
                shown += 1 if id(incoming) in kept_ids else 0
                continue
            row = rows.get(stored.id)
            if row is not None and _refilter(store, row, verdicts[id(incoming)]):
                shown += 1
    advance(session, matched.mark, now)
    logfire.info(
        "Re-matched the corpus for a changed profile: {read} read, {found} candidate(s), {shown} on the list",
        read=matched.read,
        found=len(matched.jobs),
        shown=shown,
        took_ms=matched.took_ms,
    )
    return shown


def _refilter(store: "Store", row: JobRow, verdict: str | None) -> bool:
    """A saved job the corpus re-match judged again (`verdict`: its new hidden reason, None to keep it):
    one the filters hid comes back when they now keep it and it would get in today (as in
    `Store.refilter_hidden`), and one still hidden takes the better-worded reason. Only jobs the filters
    hid: one a person decided on, a posting that isn't a job and one under the fit bar stay as they are.
    Returns whether it came back."""
    from ..services.store import save_job
    from ..sources.harvest import MIN_DESCRIPTION
    from ..sources.postings import classify

    if row.status != "hidden":
        return False
    job = store._job(row)
    if not job.hidden_reason or job.hidden_reason.startswith(("Not a job posting", filters.FIT_BELOW)):
        return False
    if verdict is not None:
        if verdict != job.hidden_reason:
            job.hidden_reason = verdict
            save_job(store.s, job)
        return False
    kind = classify(job.apply_url or "", title=job.title)
    if kind != "posting" or len(job.description_md or "") < MIN_DESCRIPTION:
        job.hidden_reason = store.NOT_A_POSTING.get(kind, store.TOO_THIN)
        save_job(store.s, job)
        return False
    job.status, job.hidden_reason = "new", None
    save_job(store.s, job)
    return True


def reset_watermark(session: "Session") -> None:
    """The account's next pass reads the whole corpus again (a profile change the filters read)."""
    queue.reset(session, account_of(session))


def postings_for(session: "Session", keys: Iterable[str]) -> dict[str, tuple[int, str | None]]:
    """`key → (posting id, closed_at)` for the corpus postings with these keys."""
    wanted = sorted(set(keys))
    found: dict[str, tuple[int, str | None]] = {}
    for start in range(0, len(wanted), CHUNK):
        rows = session.execute(
            select(PostingRow.key, PostingRow.id, PostingRow.closed_at).where(PostingRow.key.in_(wanted[start : start + CHUNK]))
        ).all()
        found.update({key: (posting_id, closed_at) for key, posting_id, closed_at in rows})
    return found


def describe(matched: Matched) -> dict[str, Any]:
    """For a run's log and the spans: what a read of the corpus found."""
    return {"read": matched.read, "candidates": len(matched.jobs), "full": matched.full, "took_ms": matched.took_ms}

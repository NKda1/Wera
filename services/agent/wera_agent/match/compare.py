"""Does the matcher find what the watchlist found? (M34, 9 Dec): `wera match compare`, and shadow mode's log.

The gate before an account goes to `corpus` is recall: of the jobs the per-account path keeps or calls
a near miss, the share the matcher's candidates hold — at least 98%. Two ways of asking:

* **`compare`** (`wera match compare --account …`), on the data there is now, with no fetch: the
  per-account path is played on the corpus's copy of the boards the account watches (every open
  posting of them, through `filters.apply`, as the watchlist judged a fetch), against the matcher over
  the whole corpus; each timed. Then the account's saved watchlist jobs (an ATS identity, still open, on
  the list or a near miss) are looked up: which the corpus holds, and which of those the matcher finds.
  The first measures the matcher; the second, the corpus's coverage of what the account really has.
* **`shadow`** (shadow mode, on each legacy watchlist run): the jobs that run just fetched and judged,
  against the matcher on the corpus now. A miss is told apart by why: the posting isn't in the corpus
  (its board isn't crawled yet, or not since the posting went up), or it is and the matcher passed it
  over — which the percolator's superset rule says never happens. Logged, and kept in the account's
  `kv` (`matcherShadow`) for `wera match status`; nothing the matcher found is saved.
"""

import time
from dataclasses import dataclass, field
from typing import Any

import logfire
from sqlalchemy import select, tuple_

from ..clock import iso, now_ms
from ..config import wera
from ..db.light import light_field
from ..db.models import CompanyRow, JobRow, PostingRow
from ..db.session import transaction
from ..domain import filters
from ..schemas.jobs import Job
from ..schemas.profile import SearchProfile
from . import run

SHADOW_KEY = "matcherShadow"
# Titles a report lists of what was missed.
SHOW = 10
# Saved jobs a person's decision or a closed vacancy leaves out of the saved-jobs check.
LEFT_OUT = ("closed", "archived", "preview", "rejected")


@dataclass
class Comparison:
    """`wera match compare`'s answer for one account."""

    account: str
    legacy: int = 0  # kept + near misses by the per-account path, on the corpus's copy of the watched boards
    found: int = 0  # of those, among the matcher's candidates
    watched_postings: int = 0  # open postings on the boards the account watches
    candidates: int = 0  # the matcher's candidates, over the whole corpus
    matcher: int = 0  # kept + near misses among them
    extra: int = 0  # of those, not on a watched board: what the matcher adds
    missed: list[str] = field(default_factory=list)
    legacy_ms: int = 0
    matcher_ms: int = 0
    saved: int = 0  # saved watchlist jobs on the list or near misses
    saved_in_corpus: int = 0  # of those, with an open posting in the corpus
    saved_found: int = 0  # of those, among the matcher's candidates
    saved_missed: list[str] = field(default_factory=list)

    @property
    def recall(self) -> float:
        return self.found / self.legacy if self.legacy else 1.0

    @property
    def saved_recall(self) -> float:
        return self.saved_found / self.saved_in_corpus if self.saved_in_corpus else 1.0


def kept_or_near(jobs: list[Job], profile: SearchProfile, now: int) -> list[Job]:
    """What the watchlist's judging keeps, and the near misses, of `jobs` (`filters.apply`, which marks the
    hidden ones: hand it jobs nobody saves)."""
    kept, hidden = filters.apply(jobs, profile, now)
    return [*kept, *(j for j in hidden if run.is_near_miss(j))]


def _watched_postings(session: Any, watched: frozenset[tuple[str, str]], now: int) -> list[Job]:
    """Every open posting of the watched boards, read as the matcher reads them (to the same lag)."""
    if not watched:
        return []
    cfg = wera().matcher
    upto = iso(now - cfg.lag_seconds * 1000)
    boards = sorted(watched)
    ids: list[int] = []
    for start in range(0, len(boards), 200):
        ids += session.scalars(
            select(PostingRow.id).where(
                tuple_(PostingRow.vendor, PostingRow.board_token).in_(boards[start : start + 200]),
                PostingRow.closed_at.is_(None),
                PostingRow.source_kind.in_(cfg.source_kinds),
                PostingRow.changed_at <= upto,
            )
        ).all()
    return [job for _, job in run.load(session, sorted(ids), now)]


def _saved(session: Any) -> list[tuple[str, str]]:
    """The account's saved watchlist jobs — an ATS identity — on the list or near misses: `(key, title)`."""
    reason = light_field(session, "hiddenReason")
    rows = session.execute(
        select(JobRow.dedupe_key, JobRow.title, JobRow.status, reason).where(
            JobRow.dedupe_key.like("ats:%"), JobRow.status.not_in(LEFT_OUT)
        )
    ).all()
    return [(key, title) for key, title, status, why in rows if status != "hidden" or (why or "").startswith(filters.NEAR_MISS)]


def compare(*, now: int | None = None) -> Comparison:
    """The account in context: the matcher against the per-account path, on the data there is now."""
    from ..services.store import Store

    at = now if now is not None else now_ms()
    with transaction() as session:
        store = Store(session, at)
        out = Comparison(account=store.account)
        profile = store.get_profile()
        watched = run.watched_boards(session)

        started = time.monotonic()
        on_boards = _watched_postings(session, watched, at)
        legacy = {j.dedupe_key: j.title for j in kept_or_near(on_boards, profile, at)}
        out.legacy_ms = int((time.monotonic() - started) * 1000)
        out.watched_postings, out.legacy = len(on_boards), len(legacy)

        started = time.monotonic()
        matched = run.collect(session, profile, at, full=True)
        mine = kept_or_near(list(matched.jobs), profile, at)
        out.matcher_ms = int((time.monotonic() - started) * 1000)
        found = {j.dedupe_key for j in matched.jobs}
        out.candidates, out.matcher = len(found), len(mine)
        out.found = len(legacy.keys() & found)
        out.missed = sorted(legacy[k] for k in legacy.keys() - found)[:SHOW]
        out.extra = len([j for j in mine if not matched.prefer(j)])

        saved = _saved(session)
        held = run.postings_for(session, [key for key, _ in saved])
        in_corpus = [(key, title) for key, title in saved if key in held and held[key][1] is None]
        out.saved, out.saved_in_corpus = len(saved), len(in_corpus)
        out.saved_found = len([key for key, _ in in_corpus if key in found])
        out.saved_missed = sorted(title for key, title in in_corpus if key not in found)[:SHOW]
    return out


def shadow(profile: SearchProfile, now: int, jobs: list[Job]) -> dict[str, Any]:
    """Shadow mode: the jobs a legacy watchlist run just fetched (employer boards only), against the matcher
    on the corpus now. Logged and kept in the account's `kv`; returns the summary."""
    from ..services.store import set_kv

    started = time.monotonic()
    boards = [j.model_copy(deep=True) for j in jobs if j.ats is not None and j.international is None]
    legacy = {j.dedupe_key: j for j in kept_or_near(boards, profile, now)}
    legacy_ms = int((time.monotonic() - started) * 1000)
    started = time.monotonic()
    with transaction() as session:
        matched = run.collect(session, profile, now, full=True)
        matcher_ms = int((time.monotonic() - started) * 1000)
        found = {j.dedupe_key for j in matched.jobs}
        missed = [k for k in legacy if k not in found]
        held = run.postings_for(session, missed)
        passed_over = [k for k in missed if k in held and held[k][1] is None]
        not_held = [k for k in missed if k not in held or held[k][1] is not None]
        crawled = set(
            (vendor, token)
            for vendor, token in session.execute(
                select(CompanyRow.vendor, CompanyRow.token).where(CompanyRow.next_due_at.is_not(None))
            )
        )
        uncrawled = [k for k in not_held if (legacy[k].ats.vendor, legacy[k].ats.board_token) not in crawled]  # type: ignore[union-attr]
        mine = kept_or_near(list(matched.jobs), profile, now)
        summary = {
            "at": iso(now),
            "legacy": len(legacy),
            "found": len(legacy) - len(missed),
            "recall": round((len(legacy) - len(missed)) / len(legacy), 4) if legacy else 1.0,
            "passedOver": len(passed_over),
            "notInCorpus": len(not_held),
            "boardNotCrawled": len(uncrawled),
            "candidates": len(found),
            "matcher": len(mine),
            "extra": len([j for j in mine if j.dedupe_key not in legacy]),
            "legacyMs": legacy_ms,
            "matcherMs": matcher_ms,
            "missed": sorted(legacy[k].title for k in passed_over)[:SHOW],
        }
        set_kv(session, SHADOW_KEY, summary)
    logfire.info(
        "Matcher shadow: {found} of {legacy} watchlist job(s) found ({recall:.1%}); {passed} passed over, "
        "{absent} not in the corpus; {extra} more from other boards",
        found=summary["found"],
        legacy=summary["legacy"],
        recall=summary["recall"],
        passed=summary["passedOver"],
        absent=summary["notInCorpus"],
        extra=summary["extra"],
        legacy_ms=legacy_ms,
        matcher_ms=matcher_ms,
    )
    return summary

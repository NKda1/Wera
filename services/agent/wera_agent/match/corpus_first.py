"""Corpus-first search (13 Dec, M35): a search asks the shared corpus before any API, Serper or Firecrawl.

The crawler reads every employer's board once and the harvest every job API's newest postings once
(M32, M35), into `postings`. A search used to ignore all of that and ask the job APIs, then Google, for
this one person. With `search.corpus_first` (or the account's own `corpusFirst`, which wins), the search
pipeline's first step is the account's matches in the corpus:

* **The whole open corpus, not past a watermark.** The percolator (`percolate`) is asked with no
  watermark, over both kinds of posting (`search.corpus_source_kinds`), bounded by recency: postings
  first seen in the last `search.corpus_days`. The watchlist's passes keep their own watermark; a search
  doesn't move it.
* **Only what the account hasn't got.** A candidate whose posting or key the account has already saved
  is left out — it is on the list, hidden, or decided — so the search scores something new.
* **Judged as anything a search reads is** (`intake.judge`, `only_these`), best CV match first
  (`prefilter.lead_ranker`), at most `search.corpus_max` of them, saving only what is kept and the near
  misses (`keep_hidden=False`), each with its `posting_id`.

The pipeline then asks the job APIs, Serper and Firecrawl only when the corpus left it short of
`surface.min` (`graphs.search_pipeline._corpus_first`).
"""

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from ..clock import iso
from ..config import SearchConfig, wera
from ..db.models import JobRow, PostingRow
from ..db.session import account_of
from ..domain import dedupe
from ..schemas.jobs import Job
from ..schemas.profile import SearchProfile
from . import percolate
from .run import CHUNK, load, watched_boards

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

# The account's own switch, in its `kv`, over `search.corpus_first`.
KEY = "corpusFirst"
DAY_MS = 24 * 3_600_000
# Characters of a posting's description the CV ranker reads beside its title (a lead's snippet).
SNIPPET = 500


def enabled(session: "Session") -> bool:
    """Whether this account's searches read the corpus first: its own switch, when set, else the platform's."""
    from ..services.store import get_kv

    own = get_kv(session, KEY)
    return own if isinstance(own, bool) else wera().search.corpus_first


def set_enabled(session: "Session", on: bool | None) -> None:
    """Sets the account's own switch, or with None takes it away (`search.corpus_first` applies again)."""
    from ..services.store import set_kv

    set_kv(session, KEY, on)


@dataclass
class Found:
    """What a search's read of the corpus found for the account, before it was judged."""

    jobs: list[Job] = field(default_factory=list)
    # Job id and dedupe key → posting id, for `upsert_jobs` (as `run.Matched.posting_ids`).
    posting_ids: dict[str, int] = field(default_factory=dict)
    read: int = 0  # postings the percolator read
    matched: int = 0  # the account's candidates among them
    known: int = 0  # of those, already saved by the account
    took_ms: int = 0


def _known(session: "Session", ids: list[int]) -> set[int]:
    """The candidates the account already has a job for: by `posting_id`, or by key for a job saved
    before there was one."""
    have: set[int] = set()
    for start in range(0, len(ids), CHUNK):
        chunk = ids[start : start + CHUNK]
        keys = dict(session.execute(select(PostingRow.key, PostingRow.id).where(PostingRow.id.in_(chunk))).all())
        have |= {i for i in session.scalars(select(JobRow.posting_id).where(JobRow.posting_id.in_(chunk))) if i is not None}
        have |= {keys[k] for k in session.scalars(select(JobRow.dedupe_key).where(JobRow.dedupe_key.in_(list(keys))))}
    return have


def collect(
    session: "Session",
    profile: SearchProfile,
    now: int,
    *,
    rank: Callable[[list[tuple[str, str]]], list[float]] | None = None,
    config: SearchConfig | None = None,
    model: Any = percolate._UNSET,
) -> Found:
    """The account's corpus candidates for a search: open, recent, not already saved, collapsed, best CV
    match first (by `rank`, else watched boards then newest), at most `corpus_max`. Reads only."""
    cfg = config or wera().search
    started = time.monotonic()
    account = account_of(session)
    watched = watched_boards(session)
    matcher = wera().matcher.model_copy(update={"source_kinds": list(cfg.corpus_source_kinds)})
    found = percolate.percolate(
        session,
        [percolate.Account(account, profile, watched, None)],
        now=now,
        config=matcher,
        model=model,
        first_seen_after=iso(now - cfg.corpus_days * DAY_MS),
    )
    ids = found.candidates.get(account, [])
    have = _known(session, ids) if ids else set()
    fresh = [i for i in ids if i not in have]
    out = Found(read=found.read, matched=len(ids), known=len(ids) - len(fresh))
    # Loaded a few past the cap: collapsing two boards' copies of one job can shorten the list.
    loaded = load(session, fresh[: max(cfg.corpus_max, 0) * 2], now)
    by_job = {id(job): posting_id for posting_id, job in loaded}
    jobs = dedupe.collapse([job for _posting_id, job in loaded])
    if rank is not None and jobs:
        scores = rank([(j.title, (j.description_md or "")[:SNIPPET]) for j in jobs])
        jobs = [j for _s, j in sorted(zip(scores, jobs, strict=True), key=lambda p: -p[0])]
    for job in jobs[: max(cfg.corpus_max, 0)]:
        out.jobs.append(job)
        posting_id = by_job.get(id(job))
        if posting_id is not None:
            out.posting_ids[job.id] = posting_id
            out.posting_ids.setdefault(job.dedupe_key, posting_id)
    # A job collapse merged keeps its own id; its posting is found by key.
    for posting_id, job in loaded:
        out.posting_ids.setdefault(job.dedupe_key, posting_id)
    out.took_ms = int((time.monotonic() - started) * 1000)
    return out

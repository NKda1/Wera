"""Which postings might suit which accounts (M34, 9 Dec): the percolator.

The corpus is read once for every account in the call, in `(changed_at, id)` order from the lowest of
their watermarks, open postings only, a chunk at a time — and only up to `matcher.lag_seconds` ago,
so a crawler's write that commits a moment late is read on the next pass rather than slipped past.
Each chunk is reduced to its distinct titles, and those are matched against every account's target
titles at once, with the filters' own title rule (MATCH-01), asked of each title as it is written:

* **the word rule** (`filters.matches_a_target`): every word a target is about is in the posting's
  title — a subset test, done as a matrix product over the targets' words;
* **a near miss** (`filters.near_miss`): two of the targets' words, or one and an early-career word;
* **title meaning** (`filters.close_in_meaning`): the title's embedding within `matcher.cosine_margin`
  of `prefilter.TITLE_MEANING_MIN` of a target's. Only where the filter itself asks the embedder (never
  in the demo or the tests, as `prefilter.title_closeness`); by the posting's stored `title_vec` when
  the same model made it, else embedded through the pre-filter's cache;
* a title with nothing left to judge once its level words go is kept by the filter, so it is a
  candidate; and an account with no titles keeps every title, so it is held to the boards it watches.

Then each candidate's place and age are checked with the filters' own rules (`location_verdict`,
`too_old`) on the posting read without its description: a job hidden for either is neither kept nor a
near miss. What is left is a **superset** of what `filters.apply` keeps or calls a near miss — the
excluded words, the seniority rule and the scheme check are left to it, and it decides.

Not covered: an international organisation's post, whose job family can make an off-target title fit
(`filters.organisation_role_fits`). None is in the corpus — the crawler reads employers' boards — and in
corpus mode the organisations are still read per account (`intake.from_watchlist`).
"""

import bisect
import time
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import logfire
import numpy as np
from pydantic import ValidationError
from sqlalchemy import and_, or_, select, true
from sqlalchemy.orm import Session

from ..clock import iso
from ..config import MatcherConfig, wera
from ..db.models import PostingRow
from ..domain import filters
from ..nodes import prefilter
from ..schemas.jobs import Job
from ..schemas.profile import SearchProfile

# Postings read per `IN (…)` when their rows are loaded.
LOAD_CHUNK = 500
# Title vectors kept for the process, by (model, title); past it the dict starts again.
VECTOR_CACHE_LIMIT = 100_000
_vectors: dict[tuple[str, str], np.ndarray] = {}
_UNSET: Any = object()


@dataclass(frozen=True, order=True)
class Mark:
    """A place in the corpus. Postings are read in `(changed_at, id)` order; a mark is the last one read."""

    at: str
    id: int

    def key(self) -> tuple[str, int]:
        return (self.at, self.id)


@dataclass(frozen=True)
class Account:
    """One account to match: its profile, the boards it watches (`(vendor, token)`), and its watermark."""

    id: str
    profile: SearchProfile
    watched: frozenset[tuple[str, str]] = frozenset()
    since: Mark | None = None

    @property
    def titles(self) -> list[str]:
        return [t.strip() for t in self.profile.titles if t.strip()]


@dataclass
class Percolation:
    """Each account's candidates — watched boards first, then newest — and how far the read got."""

    candidates: dict[str, list[int]] = field(default_factory=dict)
    mark: Mark | None = None  # the last posting read; None when nothing was past the watermarks
    read: int = 0  # postings read
    titles: int = 0  # distinct titles among them
    took: Counter = field(default_factory=Counter)  # ms: read, words, meaning, place


def _after(mark: Mark | None):  # noqa: ANN202 — a SQL expression
    if mark is None:
        return true()
    return or_(PostingRow.changed_at > mark.at, and_(PostingRow.changed_at == mark.at, PostingRow.id > mark.id))


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _chunks(ids: Sequence[int], size: int) -> Iterator[Sequence[int]]:
    for at in range(0, len(ids), size):
        yield ids[at : at + size]


class _Words:
    """The word rule and the near-miss rule for many accounts at once.

    Every account's target words make one vocabulary. A distinct target is a row of `targets`, and a
    title is a row of `postings`, over it; a target is inside a title when their product counts all of
    its words. A near miss counts the title's words among the account's (`unions`)."""

    def __init__(self, targets: list[list[str]]) -> None:
        self.has = np.array([bool(t) for t in targets], dtype=bool)
        sets = [[s for s in (filters.title_tokens(t) for t in ts) if s] for ts in targets]
        unions = [set().union(*(filters.title_tokens(t) for t in ts)) for ts in targets]
        words = sorted(set().union(*(s for one in sets for s in one), *unions))
        self.vocab = {w: i for i, w in enumerate(words)}
        distinct = list(dict.fromkeys(frozenset(s) for one in sets for s in one))
        row = {s: i for i, s in enumerate(distinct)}
        self.targets = np.zeros((len(distinct), len(words)), dtype=np.float32)
        for i, s in enumerate(distinct):
            self.targets[i, [self.vocab[w] for w in s]] = 1.0
        self.sizes = self.targets.sum(axis=1)
        self.member = np.zeros((len(distinct), len(targets)), dtype=np.float32)
        for a, one in enumerate(sets):
            for s in one:
                self.member[row[frozenset(s)], a] = 1.0
        self.unions = np.zeros((len(targets), len(words)), dtype=np.float32)
        for a, union in enumerate(unions):
            self.unions[a, [self.vocab[w] for w in union]] = 1.0

    def mask(self, titles: list[str]) -> np.ndarray:
        """`(titles × accounts)`: whether the account's title rule keeps the title or calls it a near miss."""
        tokens = [filters.title_tokens(t) for t in titles]
        postings = np.zeros((len(titles), len(self.vocab)), dtype=np.float32)
        for i, toks in enumerate(tokens):
            cols = [self.vocab[w] for w in toks if w in self.vocab]
            if cols:
                postings[i, cols] = 1.0
        if len(self.sizes):
            inside = (postings @ self.targets.T) == self.sizes[None, :]
            word = (inside.astype(np.float32) @ self.member) > 0
        else:
            word = np.zeros((len(titles), len(self.has)), dtype=bool)
        shared = postings @ self.unions.T
        # `filters.near_miss`'s own early-career pattern, read off the title as written.
        early = np.array([bool(filters._EARLY_IN_TITLE.search(t)) for t in titles], dtype=bool)
        near = (shared >= 2) | ((shared == 1) & early[:, None])
        empty = np.array([not toks for toks in tokens], dtype=bool)  # nothing to judge: the filter keeps it
        return (word | near | empty[:, None]) & self.has[None, :]


class _Meaning:
    """Title meaning for many accounts at once: every distinct target embedded once, and a title close
    enough to any of an account's targets a candidate for it."""

    def __init__(self, targets: list[list[str]], model: prefilter.Embedder, threshold: float) -> None:
        texts = list(dict.fromkeys(t for one in targets for t in one))
        self.model = model
        self.threshold = threshold
        self.member = np.zeros((len(texts), len(targets)), dtype=np.float32)
        at = {t: i for i, t in enumerate(texts)}
        for a, one in enumerate(targets):
            for t in one:
                self.member[at[t], a] = 1.0
        self.vectors = _unit(prefilter.embed_cached(texts, model)) if texts else np.zeros((0, 0), dtype=np.float32)

    @property
    def dims(self) -> int:
        return int(self.vectors.shape[1]) if self.vectors.size else 0

    def mask(self, vectors: np.ndarray) -> np.ndarray:
        close = (vectors @ self.vectors.T) >= self.threshold
        return (close.astype(np.float32) @ self.member) > 0


def _unit(vectors: np.ndarray) -> np.ndarray:
    v = np.asarray(vectors, dtype=np.float32)
    if v.ndim == 1:
        v = v[None, :]
    norms = np.linalg.norm(v, axis=1)
    norms[norms == 0] = 1.0
    return v / norms[:, None]


def _model_name(model: prefilter.Embedder) -> str:
    from ..crawler.embed import model_name

    return model_name(model)


def title_vectors(session: Session, titles: list[str], reps: dict[str, int], model: prefilter.Embedder, dims: int) -> np.ndarray:
    """Unit vectors for `titles`: this process's, else the stored `title_vec` of the posting `reps` names
    for it when the same model made it, else embedded through the pre-filter's cache, in one batch."""
    from ..crawler.embed import from_bytes

    name = _model_name(model)
    found = {t: _vectors[(name, t)] for t in titles if (name, t) in _vectors}
    missing = [t for t in titles if t not in found]
    stored: dict[str, np.ndarray] = {}
    by_id = {reps[t]: t for t in missing if t in reps}
    for chunk in _chunks(sorted(by_id), LOAD_CHUNK):
        rows = session.execute(
            select(PostingRow.id, PostingRow.title_vec, PostingRow.embed_model).where(PostingRow.id.in_(chunk))
        ).all()
        for posting_id, raw, used in rows:
            if raw and used == name:
                vector = from_bytes(raw)
                if vector.shape[0] == dims and np.isfinite(vector).all():
                    stored[by_id[posting_id]] = vector
    rest = [t for t in missing if t not in stored]
    made = dict(zip(rest, _unit(prefilter.embed_cached(rest, model)), strict=True)) if rest else {}
    fresh = {**{t: _unit(v)[0] for t, v in stored.items()}, **made}
    if len(_vectors) + len(fresh) > VECTOR_CACHE_LIMIT:
        _vectors.clear()
    _vectors.update({(name, t): v for t, v in fresh.items()})
    found.update(fresh)
    return np.stack([found[t] for t in titles]) if titles else np.zeros((0, dims), dtype=np.float32)


def percolate(
    session: Session,
    accounts: list[Account],
    *,
    now: int,
    config: MatcherConfig | None = None,
    model: Any = _UNSET,
    first_seen_after: str | None = None,
) -> Percolation:
    """Each account's candidate postings past its watermark. `model` is the title embedder (default: the
    filter's own, `prefilter._title_model` — None in the demo, when meaning isn't asked). Reads only.

    `first_seen_after` (13 Dec, M35): only postings first seen since then — a search's read of the whole
    corpus, bounded by its widest window (`match.corpus_first`)."""
    cfg = config or wera().matcher
    out = Percolation(candidates={a.id: [] for a in accounts})
    if not accounts:
        return out
    started = time.monotonic()
    targets = [a.titles for a in accounts]
    words = _Words(targets)
    model = prefilter._title_model() if model is _UNSET else model
    meaning = (
        _Meaning(targets, model, prefilter.TITLE_MEANING_MIN - cfg.cosine_margin)
        if model is not None and words.has.any()
        else None
    )
    out.took["words"] += _ms(started)
    upto = iso(now - cfg.lag_seconds * 1000)
    starts = [a.since for a in accounts]
    mark = None if any(s is None for s in starts) else min(s for s in starts if s is not None)
    # Per account: (posting id, changed_at, watched) for each title-stage hit.
    hits: dict[str, list[tuple[int, str, bool]]] = {a.id: [] for a in accounts}
    while True:
        step = time.monotonic()
        rows = session.execute(
            select(PostingRow.id, PostingRow.title, PostingRow.changed_at, PostingRow.vendor, PostingRow.board_token)
            .where(
                PostingRow.closed_at.is_(None),
                PostingRow.source_kind.in_(cfg.source_kinds),
                PostingRow.changed_at <= upto,
                PostingRow.first_seen >= first_seen_after if first_seen_after is not None else true(),
                _after(mark),
            )
            .order_by(PostingRow.changed_at, PostingRow.id)
            .limit(max(cfg.chunk, 1))
        ).all()
        out.took["read"] += _ms(step)
        if not rows:
            break
        out.read += len(rows)
        mark = Mark(rows[-1].changed_at, rows[-1].id)
        out.mark = mark
        _chunk(session, rows, accounts, words, meaning, hits, out)
        if len(rows) < max(cfg.chunk, 1):
            break
    step = time.monotonic()
    placed = _placed(session, accounts, hits, now)
    out.took["place"] += _ms(step)
    for account in accounts:
        mine = [h for h in hits[account.id] if h[0] in placed[account.id]]
        # Newest first, then the boards the account watches ahead of the rest: its ranking boost.
        mine.sort(key=lambda h: (h[1], h[0]), reverse=True)
        mine.sort(key=lambda h: not h[2])
        out.candidates[account.id] = [h[0] for h in mine]
    logfire.info(
        "Percolated {read} posting(s), {titles} title(s), for {accounts} account(s)",
        read=out.read,
        titles=out.titles,
        accounts=len(accounts),
        candidates=sum(len(c) for c in out.candidates.values()),
        took=dict(out.took),
    )
    return out


def _chunk(
    session: Session,
    rows: Sequence[Any],
    accounts: list[Account],
    words: _Words,
    meaning: _Meaning | None,
    hits: dict[str, list[tuple[int, str, bool]]],
    out: Percolation,
) -> None:
    """One chunk of postings: its distinct titles matched for every account, and each account's hits
    among the postings past its own watermark."""
    step = time.monotonic()
    titles = list(dict.fromkeys(r.title for r in rows))
    out.titles += len(titles)
    at = {t: i for i, t in enumerate(titles)}
    mask = words.mask(titles)
    out.took["words"] += _ms(step)
    if meaning is not None and meaning.dims:
        step = time.monotonic()
        # Only the titles the word rule left for some account with titles: the rest are candidates already.
        need = ~mask[:, words.has].all(axis=1)
        if need.any():
            asked = [titles[i] for i in np.flatnonzero(need)]
            reps: dict[str, int] = {}
            for r in rows:
                reps.setdefault(r.title, r.id)
            vectors = title_vectors(session, asked, reps, meaning.model, meaning.dims)
            mask[need] |= meaning.mask(vectors) & words.has[None, :]
        out.took["meaning"] += _ms(step)
    tix = np.array([at[r.title] for r in rows], dtype=np.int64)
    keys = [(r.changed_at, r.id) for r in rows]
    for a, account in enumerate(accounts):
        first = 0 if account.since is None else bisect.bisect_right(keys, account.since.key())
        if first >= len(rows):
            continue
        if account.titles:
            picked = np.flatnonzero(mask[tix[first:], a]) + first
        else:
            # No titles: the filter keeps every title, so the account keeps to the boards it watches.
            picked = [i for i in range(first, len(rows)) if (rows[i].vendor, rows[i].board_token) in account.watched]
        for i in picked:
            r = rows[int(i)]
            hits[account.id].append((r.id, r.changed_at, (r.vendor, r.board_token) in account.watched))


def light_jobs(session: Session, ids: Sequence[int]) -> dict[int, Job]:
    """Postings as jobs without their descriptions (the filters' place and age rules don't read them).
    A posting whose stored job no longer reads as one is left out, with a warning."""
    jobs: dict[int, Job] = {}
    for chunk in _chunks(sorted(ids), LOAD_CHUNK):
        rows = session.execute(
            select(PostingRow.id, PostingRow.data, PostingRow.first_seen).where(PostingRow.id.in_(chunk))
        ).all()
        for posting_id, data, first_seen in rows:
            try:
                jobs[posting_id] = Job.model_validate({**data, "descriptionMd": None, "firstSeen": first_seen})
            except ValidationError:
                logfire.warn("Posting {posting_id} doesn't read as a job; left out of the match", posting_id=posting_id)
    return jobs


def _placed(
    session: Session, accounts: list[Account], hits: dict[str, list[tuple[int, str, bool]]], now: int
) -> dict[str, set[int]]:
    """Each account's title-stage hits that its places and its recency window don't hide."""
    ids = sorted({h[0] for one in hits.values() for h in one})
    jobs = light_jobs(session, ids) if ids else {}
    placed: dict[str, set[int]] = {}
    for account in accounts:
        keep: set[int] = set()
        for posting_id, _at, _watched in hits[account.id]:
            job = jobs.get(posting_id)
            if job is None:
                continue
            where, _ = filters.location_verdict(job, account.profile)
            if where is None and filters.too_old(job, account.profile, now) is None:
                keep.add(posting_id)
        placed[account.id] = keep
    return placed

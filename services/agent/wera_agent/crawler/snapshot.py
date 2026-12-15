"""What a board's answer changed (M32, 8 Dec): the corpus kept with as few writes as it can be.

A board read four times a day mostly says what it said last time, so:

* **An unchanged answer writes nothing.** Its digest (`body_hash`) matches the board's, and the only
  write is the check itself on the board's row (`companies.record_check`) — no posting is touched.
* **Otherwise its postings are compared, in bulk, by key** (`dedupe.key_for`, the posting's own ATS
  identity): a new posting is inserted; a known one is updated only when its `content_hash` moved
  (then its vectors are cleared for the embed pass), or reopened if it had closed; one that is
  merely seen again is left alone. "When was it last seen" is the board's `last_checked_at`, not a
  write per posting per refresh.
* **A posting is closed only after a complete snapshot.** A board that didn't answer never reaches
  here, so — as `ats_feeds.closed_tokens` does for the watchlist — only a board that answered can
  close anything. And an answer marked partial (`ats_feeds.complete`: a paged list its page cap cut
  short) closes nothing either: absence from a partial list isn't evidence a job closed.

`data` is the normalised `Job` without its description (the `description` column holds that), so
the text is stored once; `job_of` puts them back together.

**Details only for new postings** (M33's `known`). A vendor whose list has no descriptions
(`ats_feeds.DETAIL_VENDORS`) costs a request per posting for its text, so the crawler tells the
fetch which postings' text the corpus already holds (`held_texts`) and only the others are asked.
Those come back without a description, and `apply` gives them the stored one before normalising, so
a posting merely seen again still hashes the same and writes nothing.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from ..clock import iso, parse_ms
from ..config import Company
from ..db.models import CompanyRow, PostingRow
from ..domain import dedupe
from ..schemas.jobs import Job
from ..services.companies import record_check
from ..sources import ats_feeds, normalise

SOURCE_ATS = "ats"
SOURCE_FEED = "feed"
# Ids per UPDATE … WHERE id IN (…), and closed postings per DELETE, so no statement grows without bound.
CHUNK = 500
PRUNE_BATCH = 5000


class Unreadable(Exception):
    """A board answered with something its vendor's parser couldn't read: a failed read, closing nothing."""


@dataclass
class Outcome:
    """One snapshot: whether it changed anything, and what it wrote."""

    changed: bool
    postings: int = 0  # the postings the answer listed
    inserted: int = 0
    updated: int = 0
    reopened: int = 0
    closed: int = 0
    complete: bool = True
    hash_skipped: bool = False  # the answer was the last one, byte for byte: nothing compared or written


def body_hash(body: Any) -> str:
    """A digest of a board's raw answer: its text (XML feeds) or its JSON, keys sorted."""
    raw = body if isinstance(body, str) else json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def content_hash(job: Job) -> str:
    """A digest of what a posting says — not when WERA saw it — so a re-read changes nothing."""
    loc = job.location
    parts = [
        job.title,
        job.company,
        loc.raw,
        loc.city or "",
        loc.country or "",
        job.remote or "",
        job.apply_url or "",
        job.posted_at or "",
        job.closes_at or "",
        job.description_md or "",
    ]
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:32]


def complete(body: Any) -> bool:
    """Whether an answer lists the whole board, so a posting missing from it has closed: the watchlist's
    own rule (`ats_feeds.complete`, a paged list its page cap cut short is marked `truncated`)."""
    return ats_feeds.complete(body)


def held_texts(session: Session, vendor: str, token: str) -> set[str]:
    """The posting ids of a board whose description the corpus already holds: a detail vendor's fetch
    asks only for the others (`ats_feeds.fetch_body(known=…)`)."""
    rows = session.scalars(
        select(PostingRow.external_id).where(
            PostingRow.vendor == vendor,
            PostingRow.board_token == token,
            PostingRow.external_id.is_not(None),
            PostingRow.description.is_not(None),
            PostingRow.description != "",
        )
    ).all()
    return {r for r in rows if r}


def _with_held_text(session: Session, company: Company, listed: list[Any], known: set[str]) -> None:
    """Gives each listed posting that came back without its text, because the fetch was told the corpus
    holds it (`known`), the stored description — before normalising, so everything read from the text
    (salary, seniority, language) is read from the real one."""
    missing = [f for f in listed if not (f.description or "").strip() and f.ats.job_id in known]
    if not missing:
        return
    stored: dict[str, str] = {}
    ids = sorted({f.ats.job_id for f in missing})
    for start in range(0, len(ids), CHUNK):
        rows = session.execute(
            select(PostingRow.external_id, PostingRow.description).where(
                PostingRow.vendor == company.vendor,
                PostingRow.board_token == company.token,
                PostingRow.external_id.in_(ids[start : start + CHUNK]),
            )
        ).all()
        stored.update({external_id: description for external_id, description in rows if description})
    for feed_job in missing:
        if text := stored.get(feed_job.ats.job_id):
            feed_job.description = text


def job_of(row: PostingRow) -> Job:
    """A posting as the normalised `Job` it was stored from, description included."""
    return Job.model_validate({**row.data, "descriptionMd": row.description, "firstSeen": row.first_seen})


def _when(value: str | None) -> str | None:
    """A source's timestamp as WERA writes them (UTC, milliseconds, a Z), or None if it isn't one."""
    if not value:
        return None
    try:
        return iso(parse_ms(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _values(job: Job, now_ms: int) -> dict[str, Any]:
    """The columns a posting's content decides — everything but its id, key, board and dates of record."""
    country = job.location.country if job.location.country and len(job.location.country) == 2 else None
    return {
        "external_id": job.ats.job_id[:256] if job.ats else None,
        "title": job.title,
        "title_norm": dedupe.normalise_title(job.title),
        "company": job.company,
        "country": country,
        "city": job.location.city,
        "remote": job.remote,
        "posted_at": _when(job.posted_at),
        "closes_at": normalise.closing_date(job.closes_at, now_ms),
        "content_hash": content_hash(job),
        "description": job.description_md,
        "data": job.model_dump(mode="json", exclude={"description_md"}),
    }


def _insert(session: Session):  # noqa: ANN202 — an INSERT statement
    """An INSERT that skips a key already stored: two snapshots can never write one posting twice."""
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:  # pragma: no cover — WERA runs on these two
        from sqlalchemy import insert

        return insert(PostingRow)
    return insert(PostingRow).on_conflict_do_nothing(index_elements=["key"])


def upsert(
    session: Session,
    vendor: str,
    token: str,
    jobs: dict[str, Job],
    *,
    now_ms: int,
    close_missing: bool,
    source_kind: str = SOURCE_ATS,
) -> Outcome:
    """One board's postings, by key, against what the corpus holds for that board: new ones inserted,
    changed ones updated, closed ones reopened, and — when `close_missing` — the open ones the
    snapshot no longer lists closed. Nothing is written for a posting that is simply still there."""
    now = iso(now_ms)
    known = {
        row.key: row
        for row in session.execute(
            select(PostingRow.id, PostingRow.key, PostingRow.content_hash, PostingRow.closed_at).where(
                PostingRow.vendor == vendor, PostingRow.board_token == token
            )
        ).all()
    }
    fresh: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    reopened: list[int] = []
    for key, job in jobs.items():
        values = _values(job, now_ms)
        row = known.get(key)
        if row is None:
            fresh.append(
                {"key": key, "source_kind": source_kind, "vendor": vendor, "board_token": token, **values}
                | {"first_seen": now, "changed_at": now, "closed_at": None}
            )
        elif row.content_hash != values["content_hash"]:
            # What it says changed, so its vectors no longer say it: the embed pass makes them again.
            changed.append(
                {
                    "id": row.id,
                    **values,
                    "changed_at": now,
                    "closed_at": None,
                    "title_vec": None,
                    "text_vec": None,
                    "embed_model": None,
                }
            )
        elif row.closed_at is not None:
            reopened.append(row.id)
    if fresh:
        session.execute(_insert(session), fresh)
    if changed:
        session.execute(update(PostingRow), changed)
    for start in range(0, len(reopened), CHUNK):
        ids = reopened[start : start + CHUNK]
        session.execute(
            update(PostingRow)
            .where(PostingRow.id.in_(ids))
            .values(closed_at=None, changed_at=now)
            .execution_options(synchronize_session=False)
        )
    gone: list[int] = []
    if close_missing:
        gone = [row.id for key, row in known.items() if key not in jobs and row.closed_at is None]
        for start in range(0, len(gone), CHUNK):
            ids = gone[start : start + CHUNK]
            session.execute(
                update(PostingRow)
                .where(PostingRow.id.in_(ids))
                .values(closed_at=now, changed_at=now)
                .execution_options(synchronize_session=False)
            )
    return Outcome(
        changed=bool(fresh or changed or reopened or gone),
        postings=len(jobs),
        inserted=len(fresh),
        updated=len(changed),
        reopened=len(reopened),
        closed=len(gone),
        complete=close_missing,
    )


def apply(
    session: Session,
    company: Company,
    body: Any,
    *,
    now_ms: int,
    etag: str | None = None,
    last_modified: str | None = None,
    known: set[str] | None = None,
) -> Outcome:
    """A board's answer, which its fetch says is whole (no error), into the corpus, and the check onto
    the board's row. `known` is what the fetch was told the corpus holds the text of (`held_texts`).
    Raises `Unreadable` before writing anything when the vendor's parser can't read it."""
    row = session.get(CompanyRow, (company.vendor, company.token))
    digest = body_hash(body)
    if row is not None:
        # Stored only, for a conditional GET later — and only where `wera crawl probe` saw a 304.
        row.etag = (etag or "")[:256] or row.etag
        row.last_modified = (last_modified or "")[:64] or row.last_modified
    if row is not None and row.body_hash == digest:
        record_check(session, company.vendor, company.token, True, row.last_job_count)
        return Outcome(changed=False, postings=row.last_job_count or 0, hash_skipped=True)
    try:
        listed = ats_feeds.parse(company, body)
    except Exception as exc:  # noqa: BLE001 — a shape WERA doesn't recognise is a failed read, as `fetch_one` has it
        raise Unreadable(f"{company.vendor}:{company.token} returned something WERA couldn't read") from exc
    if known:
        _with_held_text(session, company, listed, known)
    jobs: dict[str, Job] = {}
    for feed_job in listed:
        job = normalise.from_feed(feed_job, now_ms)
        jobs.setdefault(dedupe.key_for(job), job)
    outcome = upsert(session, company.vendor, company.token, jobs, now_ms=now_ms, close_missing=complete(body))
    if row is not None:
        row.body_hash = digest
        if outcome.changed:
            row.last_changed_at = iso(now_ms)
    record_check(session, company.vendor, company.token, True, len(jobs))
    return outcome


def prune_closed(session: Session, *, now_ms: int, days: int) -> int:
    """Deletes postings closed more than `days` ago, a batch at a time; returns how many. The corpus is
    re-crawlable, not a record: a job that matters to someone is in their own `jobs`."""
    if days <= 0:
        return 0
    cutoff = iso(now_ms - days * 86_400_000)
    ids = session.scalars(
        select(PostingRow.id).where(PostingRow.closed_at.is_not(None), PostingRow.closed_at < cutoff).limit(PRUNE_BATCH)
    ).all()
    if not ids:
        return 0
    for start in range(0, len(ids), CHUNK):
        session.execute(delete(PostingRow).where(PostingRow.id.in_(ids[start : start + CHUNK])))
    return len(ids)

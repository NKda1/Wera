"""M34 (9 Dec): a small postings corpus and a stand-in title embedder for the matcher's tests."""

import hashlib
import re

import numpy as np
from sqlalchemy import select

from wera_agent import clock
from wera_agent.clock import iso
from wera_agent.crawler import snapshot
from wera_agent.db.models import PostingRow
from wera_agent.db.session import transaction
from wera_agent.domain import dedupe
from wera_agent.nodes import prefilter
from wera_agent.schemas.jobs import Ats, Job, Location
from wera_agent.schemas.profile import SearchProfile
from wera_agent.sources import normalise
from wera_agent.sources.ats_feeds import FeedJob

BASE_PROFILE = {
    "titles": ["Software Engineer"],
    "skills": ["Python"],
    "locations": [],
    "remote": "any",
    "seniority": ["graduate", "junior", "entry"],
    "exclude": [],
    "sites": [],
    "recency": "21d",
    "channels": {"boardSearch": True, "inbox": True, "watchlist": True},
    "generatedFromCvVersion": 1,
    "updatedAt": "2026-12-01T00:00:00.000Z",
}
HOUR = 3_600_000
DAY = 24 * HOUR
DESCRIPTION = "We build reliable software for real customers. Python, testing and care. " * 6


def profile(**over) -> SearchProfile:
    """A search profile: a plain one, with `over` (field names) put on it unchecked."""
    return SearchProfile.model_validate(BASE_PROFILE).model_copy(update=over)


def posting(title: str, **over) -> Job:
    """A posting as the crawler would store it: a board's feed job (`feed`), normalised."""
    return normalise.from_feed(feed(title, **over), clock.now_ms())


def feed(
    title: str,
    *,
    vendor: str = "greenhouse",
    token: str = "acme",
    job_id: str | None = None,
    city: str | None = "London",
    country: str | None = "GB",
    raw: str | None = None,
    remote: str | None = None,
    posted_days_ago: float | None = 1,
    company: str | None = None,
    description: str = DESCRIPTION,
) -> FeedJob:
    """A posting as its board's feed describes it."""
    now = clock.now_ms()
    posted = iso(now - int(posted_days_ago * DAY)) if posted_days_ago is not None else None
    jid = job_id or hashlib.sha1(f"{vendor}:{token}:{title}:{city}:{raw}".encode()).hexdigest()[:12]
    return FeedJob(
        ats=Ats(vendor=vendor, board_token=token, job_id=jid),
        title=title,
        company=company or token.title(),
        location=Location(city=city, country=country, raw=raw if raw is not None else ", ".join(p for p in (city, country) if p)),
        # A link `sources.postings.classify` reads as one posting, as a real Greenhouse one is.
        apply_url=f"https://boards.greenhouse.io/{token}/jobs/{int(hashlib.sha1(jid.encode()).hexdigest()[:8], 16)}",
        description=description,
        posted_at=posted,
        remote=remote,
    )


def store(jobs: list[Job], *, at: int | None = None, close_missing: bool = False) -> dict[str, int]:
    """Writes the postings into the corpus, a board at a time, as of `at` (default an hour ago, so the
    matcher's lag doesn't hold them back). Returns key → posting id."""
    when = at if at is not None else clock.now_ms() - HOUR
    boards: dict[tuple[str, str], dict[str, Job]] = {}
    for job in jobs:
        assert job.ats is not None
        boards.setdefault((job.ats.vendor, job.ats.board_token), {})[dedupe.key_for(job)] = job
    with transaction() as session:
        for (vendor, token), found in boards.items():
            snapshot.upsert(session, vendor, token, found, now_ms=when, close_missing=close_missing)
    return ids()


def ids() -> dict[str, int]:
    with transaction() as session:
        return {key: posting_id for key, posting_id in session.execute(select(PostingRow.key, PostingRow.id))}


def all_jobs() -> list[Job]:
    """Every open posting, as the job it was stored from."""
    with transaction() as session:
        rows = session.scalars(select(PostingRow).where(PostingRow.closed_at.is_(None))).all()
        return [snapshot.job_of(r) for r in rows]


# What the stand-in embedder hears in a title: words mapped to a meaning, the rest ignored.
MEANINGS = {
    "financial": "finance",
    "finance": "finance",
    "fp&a": "finance",
    "treasury": "finance",
    "analyst": "analyst",
    "analysis": "analyst",
    "data": "data",
    "software": "software",
    "engineer": "engineer",
    "developer": "engineer",
    "programmer": "engineer",
    "nurse": "nurse",
    "nursing": "nurse",
}


class MeaningEmbedder:
    """Titles that mean the same, by `MEANINGS`, get the same vector; anything else is orthogonal."""

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), prefilter.DIMENSIONS), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in re.findall(r"[a-z&]+", text.lower()):
                meaning = MEANINGS.get(word)
                if meaning is not None:
                    out[row, int(hashlib.md5(meaning.encode()).hexdigest(), 16) % prefilter.DIMENSIONS] += 1.0  # noqa: S324
        return out


def use_meaning(monkeypatch) -> MeaningEmbedder:
    """The filters and the matcher both judge title meaning, by the stand-in, with no cache in the way."""
    from wera_agent.match import percolate

    model = MeaningEmbedder()
    monkeypatch.setattr(prefilter, "_title_model", lambda: model)
    monkeypatch.setattr(prefilter, "_titles", {})
    monkeypatch.setattr(prefilter, "_vectors", {})
    monkeypatch.setattr(prefilter, "_redis", lambda: None)
    monkeypatch.setattr(percolate, "_vectors", {})
    return model

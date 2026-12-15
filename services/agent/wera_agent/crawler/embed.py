"""Vectors for the corpus (M32, 8 Dec): each new or changed posting embedded once, beside the fetching.

The matcher (M34) compares every posting's title, and its text, with every account's targets, so the
vectors are worked out once here rather than per account per run. Each posting gets two:

* **`title_vec`**, of its normalised title (`dedupe.normalise_title`). The same few thousand titles
  come back across boards ("software engineer"), so they are cached by that title — in this process,
  then in Redis through `prefilter.embed_cached` — and a batch embeds only the titles it hasn't met.
* **`text_vec`**, of `prefilter.job_text`: the title, company, place and the description's start,
  the same text the pre-filter compares with a CV. Embedded straight from the model, never through
  the Redis cache: each text is one posting's, kept in its row, and a million of them in Upstash
  would be gigabytes of vectors nobody asks Redis for again.

Both are stored unit-length as float16 (384 dimensions, 768 bytes), the same bytes on SQLite and
Postgres; a cosine is then a dot product. The model is `prefilter.embedder`'s — the hash embedder in
demo mode and the tests. The pass takes a batch at a time from the postings still without vectors
(`ix_postings_unembedded`), and the crawler runs it in its own loop with a pause between batches, so
embedding never holds up a fetch.
"""

import threading

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..db.models import UNEMBEDDED_SQL, PostingRow
from ..nodes import prefilter
from .snapshot import job_of

HASH_MODEL = "hash"
# The title cache's size; past it the dict starts again (Redis still has the vectors).
TITLE_CACHE_LIMIT = 50_000
_titles: dict[tuple[str, str], np.ndarray] = {}  # (model, normalised title) → vector
_titles_lock = threading.Lock()


def to_bytes(vector: np.ndarray) -> bytes:
    """A vector as stored: unit length, float16. A zero vector stays zero."""
    v = np.asarray(vector, dtype=np.float32)
    norm = float(np.linalg.norm(v))
    return (v / norm if norm else v).astype(np.float16).tobytes()


def from_bytes(raw: bytes) -> np.ndarray:
    """A stored vector back as float32, for arithmetic."""
    return np.frombuffer(raw, dtype=np.float16).astype(np.float32)


def model_name(model: prefilter.Embedder) -> str:
    return HASH_MODEL if isinstance(model, prefilter.HashEmbedder) else prefilter.MODEL_NAME


def pending(session: Session, limit: int) -> list[PostingRow]:
    """The open postings still without vectors, oldest first. The filter is the partial index's own
    predicate, written out, so the database reads the index rather than the corpus."""
    return list(session.scalars(select(PostingRow).where(text(UNEMBEDDED_SQL)).order_by(PostingRow.id).limit(limit)).all())


def _title_vectors(titles: list[str], model: prefilter.Embedder) -> dict[str, np.ndarray]:
    """Each title's vector, embedding only the ones this process hasn't met with this model, in one batch."""
    name = model_name(model)
    with _titles_lock:
        found = {t: _titles[(name, t)] for t in titles if (name, t) in _titles}
    fresh = [t for t in dict.fromkeys(titles) if t not in found]
    if fresh:
        made = dict(zip(fresh, prefilter.embed_cached(fresh, model), strict=True))
        with _titles_lock:
            if len(_titles) + len(made) > TITLE_CACHE_LIMIT:
                _titles.clear()
            _titles.update({(name, t): v for t, v in made.items()})
        found.update(made)
    return found


def embed_batch(session: Session, *, limit: int, model: prefilter.Embedder | None = None) -> int:
    """Embeds up to `limit` postings still without vectors; returns how many."""
    rows = pending(session, limit)
    if not rows:
        return 0
    if model is None:
        from ..settings import get_settings

        model = prefilter.embedder(get_settings().wera_demo_mode)
    name = model_name(model)
    titles = [row.title_norm or row.title for row in rows]
    by_title = _title_vectors(titles, model)
    texts = model.embed([prefilter.job_text(job_of(row)) for row in rows])
    for row, title, vector in zip(rows, titles, texts, strict=True):
        row.title_vec = to_bytes(by_title[title])
        row.text_vec = to_bytes(vector)
        row.embed_model = name
    session.flush()
    return len(rows)

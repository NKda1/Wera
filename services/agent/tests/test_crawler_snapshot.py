"""M32 (8 Dec): what a board's answer writes to the postings corpus — as little as possible.

An unchanged answer writes no posting; a changed one inserts the new postings and updates only those
whose content changed; a posting is closed only after a complete snapshot. Writes are counted at the
cursor, so "nothing was written" means no INSERT, UPDATE or DELETE reached `postings` at all.
"""

from collections.abc import Iterator
from contextlib import contextmanager

import numpy as np
import pytest
from sqlalchemy import event, func, select

from wera_agent import clock
from wera_agent.config import Company
from wera_agent.crawler import embed, snapshot
from wera_agent.db.models import CompanyRow, PostingRow
from wera_agent.db.session import engine, transaction
from wera_agent.nodes import prefilter

ACME = Company(name="Acme", vendor="greenhouse", token="acme")  # type: ignore[arg-type]
SR = Company(name="Smart Co", vendor="smartrecruiters", token="smartco")  # type: ignore[arg-type]
HOUR = 3_600_000


def gh_job(job_id: int, title: str, text: str = "Build things.") -> dict:
    return {
        "id": job_id,
        "title": title,
        "company_name": "Acme",
        "absolute_url": f"https://job-boards.greenhouse.io/acme/jobs/{job_id}",
        "location": {"name": "London, United Kingdom"},
        "content": f"&lt;p&gt;{text}&lt;/p&gt;",
        "first_published": "2026-11-20T09:00:00-05:00",
    }


ANALYST = gh_job(1, "Data Analyst", "Analyse data with SQL and Python.")
ENGINEER = gh_job(2, "Software Engineer", "Write Python services.")


@pytest.fixture
def board(migrated) -> None:
    with transaction() as session:
        for vendor, token in (("greenhouse", "acme"), ("smartrecruiters", "smartco")):
            session.add(
                CompanyRow(
                    vendor=vendor,
                    token=token,
                    name=token.title(),
                    role_families=[],
                    countries=[],
                    source="discovery",
                    enabled=True,
                    consecutive_failures=0,
                )
            )


@contextmanager
def posting_writes() -> Iterator[list[str]]:
    """Every INSERT, UPDATE or DELETE that reaches `postings`, as SQL."""
    seen: list[str] = []

    def listen(conn, cursor, statement, params, context, executemany):  # noqa: ANN001
        sql = statement.lstrip().upper()
        if sql.startswith(("INSERT", "UPDATE", "DELETE")) and "POSTINGS" in sql.split("SET")[0]:
            seen.append(statement)

    event.listen(engine(), "before_cursor_execute", listen)
    try:
        yield seen
    finally:
        event.remove(engine(), "before_cursor_execute", listen)


def apply(body, company: Company = ACME, **kwargs) -> snapshot.Outcome:
    with transaction() as session:
        return snapshot.apply(session, company, body, now_ms=clock.now_ms(), **kwargs)


def postings() -> dict[str, PostingRow]:
    with transaction() as session:
        return {row.external_id: row for row in session.scalars(select(PostingRow))}


class TestTheFirstRead:
    def test_every_posting_is_inserted_with_its_fields(self, board):
        out = apply({"jobs": [ANALYST, ENGINEER]})
        assert (out.changed, out.inserted, out.updated, out.closed) == (True, 2, 0, 0)
        rows = postings()
        analyst = rows["1"]
        assert analyst.key == "ats:greenhouse:acme:1"
        assert (analyst.source_kind, analyst.vendor, analyst.board_token) == ("ats", "greenhouse", "acme")
        assert analyst.title == "Data Analyst" and analyst.title_norm == "data analyst"
        assert (analyst.country, analyst.city) == ("GB", "London")
        assert analyst.posted_at == "2026-11-20T14:00:00.000Z"  # as WERA writes times: UTC, a Z
        assert analyst.description == "Analyse data with SQL and Python."
        assert analyst.closed_at is None and analyst.first_seen == analyst.changed_at
        # The description is stored once, in its column; `job_of` puts the Job back together.
        assert "descriptionMd" not in analyst.data
        job = snapshot.job_of(analyst)
        assert job.description_md == analyst.description and job.dedupe_key == analyst.key

    def test_the_board_row_records_the_read(self, board):
        apply({"jobs": [ANALYST]}, etag='"v1"', last_modified="Mon, 07 Dec 2026 10:00:00 GMT")
        with transaction() as session:
            row = session.get(CompanyRow, ("greenhouse", "acme"))
            assert (row.last_status, row.last_job_count, row.consecutive_failures) == ("ok", 1, 0)
            assert row.body_hash and row.last_changed_at
            assert (row.etag, row.last_modified) == ('"v1"', "Mon, 07 Dec 2026 10:00:00 GMT")


class TestNothingChanged:
    def test_the_same_answer_writes_no_posting(self, board):
        apply({"jobs": [ANALYST, ENGINEER]})
        clock.advance(6 * HOUR)
        with posting_writes() as writes:
            out = apply({"jobs": [ANALYST, ENGINEER]})
        assert writes == []
        assert out.hash_skipped and not out.changed
        with transaction() as session:
            row = session.get(CompanyRow, ("greenhouse", "acme"))
            # Only the board says it was read again.
            assert row.last_checked_at == clock.iso(clock.now_ms()) and row.last_changed_at < row.last_checked_at

    def test_a_different_answer_with_the_same_postings_writes_none_either(self, board):
        apply({"jobs": [ANALYST, ENGINEER]})
        with posting_writes() as writes:
            out = apply({"jobs": [ENGINEER, ANALYST], "meta": {"total": 2}})
        assert writes == []
        assert not out.hash_skipped and not out.changed and out.postings == 2


class TestChanges:
    def test_only_the_new_and_the_changed_postings_are_written(self, board):
        apply({"jobs": [ANALYST, ENGINEER]})
        with transaction() as session:
            session.execute(PostingRow.__table__.update().values(title_vec=b"x" * 768, text_vec=b"y" * 768, embed_model="hash"))
        before = postings()
        clock.advance(HOUR)
        edited = gh_job(1, "Data Analyst", "Analyse data with SQL, Python and dbt.")
        with posting_writes() as writes:
            out = apply({"jobs": [edited, ENGINEER, gh_job(3, "Product Manager")]})
        assert (out.inserted, out.updated, out.closed) == (1, 1, 0)
        # One INSERT for the new posting and one UPDATE for the edited one: none for the unchanged one.
        assert [w.lstrip().split()[0].upper() for w in writes] == ["INSERT", "UPDATE"]
        after = postings()
        assert after["1"].description.endswith("and dbt.")
        assert after["1"].changed_at > before["1"].changed_at
        # What it says changed, so its vectors are made again; the untouched posting keeps everything.
        assert after["1"].text_vec is None and after["1"].embed_model is None
        assert after["2"].changed_at == before["2"].changed_at and after["2"].text_vec == b"y" * 768
        assert after["1"].first_seen == before["1"].first_seen

    def test_a_posting_gone_from_a_complete_answer_is_closed_and_one_back_is_reopened(self, board):
        apply({"jobs": [ANALYST, ENGINEER]})
        clock.advance(HOUR)
        out = apply({"jobs": [ANALYST]})
        assert out.closed == 1
        assert postings()["2"].closed_at == clock.iso(clock.now_ms())
        assert postings()["1"].closed_at is None
        clock.advance(HOUR)
        out = apply({"jobs": [ANALYST, ENGINEER]})
        assert (out.reopened, out.inserted, out.updated) == (1, 0, 0)
        assert postings()["2"].closed_at is None

    def test_a_partial_answer_closes_nothing(self, board):
        apply({"jobs": [ANALYST, ENGINEER]})
        out = apply({"jobs": [ANALYST], "truncated": True})
        assert out.closed == 0 and not out.complete
        assert all(row.closed_at is None for row in postings().values())

    def test_an_answer_the_parser_cant_read_writes_nothing(self, board):
        apply({"jobs": [ANALYST]})
        with posting_writes() as writes, pytest.raises(snapshot.Unreadable):
            apply([{"not": "greenhouse"}])
        assert writes == []
        assert postings()["1"].closed_at is None

    def test_closed_postings_are_pruned_after_the_retention(self, board):
        apply({"jobs": [ANALYST, ENGINEER]})
        apply({"jobs": [ANALYST]})
        clock.advance(31 * 24 * HOUR)
        with transaction() as session:
            assert snapshot.prune_closed(session, now_ms=clock.now_ms(), days=30) == 1
        assert set(postings()) == {"1"}


def sr_body(*, with_detail: bool) -> dict:
    body = {
        "content": [
            {
                "id": "77",
                "name": "Credit Analyst",
                "location": {"city": "Paris", "country": "fr"},
                "releasedDate": "2026-11-30T10:00:00Z",
            }
        ],
        "totalFound": 1,
    }
    if with_detail:
        body["details"] = {"77": {"jobAd": {"sections": {"jobDescription": {"text": "<p>Model credit risk.</p>"}}}}}
    return body


class TestDetailsOnlyForNewPostings:
    def test_a_known_postings_text_is_kept_when_the_fetch_skipped_its_detail(self, board):
        apply(sr_body(with_detail=True), SR)
        with transaction() as session:
            known = snapshot.held_texts(session, "smartrecruiters", "smartco")
        assert known == {"77"}
        # The fetch was told the corpus has posting 77's text, so its detail wasn't asked for.
        with posting_writes() as writes:
            out = apply(sr_body(with_detail=False), SR, known=known)
        assert writes == [] and not out.changed
        assert postings()["77"].description == "Model credit risk."


class CountingEmbedder(prefilter.HashEmbedder):
    def __init__(self) -> None:
        self.texts: list[str] = []

    def embed(self, texts: list[str]) -> np.ndarray:
        self.texts += texts
        return super().embed(texts)


class TestEmbedding:
    def test_new_postings_get_unit_float16_vectors_and_each_title_is_embedded_once(self, board, monkeypatch):
        monkeypatch.setattr(embed, "_titles", {})
        twin = {**gh_job(4, "Data Analyst"), "location": {"name": "Leeds, United Kingdom"}}
        apply({"jobs": [ANALYST, ENGINEER, twin]})
        model = CountingEmbedder()
        with transaction() as session:
            assert embed.embed_batch(session, limit=10, model=model) == 3
        # Two titles for three postings, then each posting's text.
        assert model.texts[:2] == ["data analyst", "software engineer"] and len(model.texts) == 5
        rows = postings()
        for row in rows.values():
            assert len(row.title_vec) == len(row.text_vec) == 768 and row.embed_model == "hash"
            assert np.linalg.norm(embed.from_bytes(row.text_vec)) == pytest.approx(1.0, abs=1e-2)
        assert rows["1"].title_vec == rows["4"].title_vec
        with transaction() as session:
            assert embed.pending(session, 10) == []
            assert embed.embed_batch(session, limit=10, model=model) == 0

    def test_closed_postings_are_not_embedded(self, board, monkeypatch):
        monkeypatch.setattr(embed, "_titles", {})
        apply({"jobs": [ANALYST, ENGINEER]})
        apply({"jobs": [ANALYST]})
        with transaction() as session:
            assert [row.external_id for row in embed.pending(session, 10)] == ["1"]
            assert session.scalar(select(func.count()).select_from(PostingRow)) == 2

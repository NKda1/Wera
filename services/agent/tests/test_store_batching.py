"""3 Dec: the store's batched writes and narrow reads, which must change the round trips and nothing else.

A feed run saved 3,700 jobs nobody had changed with a `session.get` and a whole-JSON UPDATE each
(287 s on Supabase), and the Jobs screen looked each fit report up three times per job (20 s).
These pin what the batched versions keep: the same `(stored, new_ids)`, the same rows, the same
lists — and that a re-sighting writes only `lastSeen`/`lastConfirmedAt`, in place.
"""

import json
import os
import random
import re
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import event, select, text

from wera_agent.clock import iso, now_ms
from wera_agent.db.models import NEAR_MISS_SQL, FitReportRow, JobRow
from wera_agent.db.session import engine, owned
from wera_agent.domain import dedupe, filters
from wera_agent.schemas.jobs import Ats, Job, JobSource, Location
from wera_agent.services.store import Store

DAY_MS = 24 * 60 * 60 * 1000
OLD = iso(now_ms() - 3 * DAY_MS)


def job(job_id: str, *, channel: str = "board_search", **over) -> Job:
    base = {
        "id": job_id,
        "dedupe_key": "",
        "title": f"Data Analyst {job_id}",
        "company": "Harbour Analytics",
        "location": Location(city="London", country="GB", raw="London"),
        "remote": None,
        "description_md": "Model the numbers. " * 30,
        "description_status": "full",
        "apply_url": f"https://boards.greenhouse.io/harbour/jobs/{job_id}",
        "sources": [JobSource(channel=channel, detail="harbour", seen_at=OLD)],
        "language": "en",
        "first_seen": OLD,
        "last_seen": OLD,
        "status": "new",
    }
    made = Job.model_validate(base | over)
    made.dedupe_key = made.dedupe_key or dedupe.key_for(made)  # as a search saves it
    return made


def stored(store: Store, job_id: str) -> Job:
    return store._job(store._job_row(job_id))


@contextmanager
def statements() -> Iterator[list[tuple[str, str]]]:
    """Every SQL statement sent while the block runs, with its parameters as text."""
    sent: list[tuple[str, str]] = []

    def record(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001, ARG001
        # psycopg's `Jsonb` shortens its repr, so its value is written out in full.
        sent.append((re.sub(r"\s+", " ", statement), json.dumps(parameters, default=lambda v: getattr(v, "obj", str(v)))))

    event.listen(engine(), "before_cursor_execute", record)
    try:
        yield sent
    finally:
        event.remove(engine(), "before_cursor_execute", record)


def updates(sent: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(sql, params) for sql, params in sent if sql.startswith("UPDATE jobs")]


def saved_in_db(store: Store, job_id: str) -> dict:
    """The row as the database holds it, not as the session remembers it."""
    store.s.flush()
    store.s.expire_all()
    return owned(store.s, JobRow, job_id).data


class TestAReSightingNothingChanged:
    def test_writes_only_the_bookkeeping_in_place(self, store):
        store.upsert_jobs([job("j1", channel="watchlist")])
        store.s.flush()
        before = saved_in_db(store, "j1")
        with statements() as sent:
            got, new_ids = store.upsert_jobs([job("j1", channel="watchlist")])
            store.s.flush()
        assert new_ids == set()
        assert [j.id for j in got] == ["j1"]
        # One UPDATE, carrying the two stamps and none of the job's text.
        [(sql, params)] = updates(sent)
        assert "Model the numbers" not in params
        assert "lastSeen" in params and "lastConfirmedAt" in params
        assert "json_patch" in sql or "||" in sql
        after = saved_in_db(store, "j1")
        assert after["lastSeen"] == after["lastConfirmedAt"] == iso(store.now)
        assert {k: v for k, v in after.items() if k not in ("lastSeen", "lastConfirmedAt")} == {
            k: v for k, v in before.items() if k not in ("lastSeen", "lastConfirmedAt")
        }

    def test_a_board_card_bumps_last_seen_but_never_confirms(self, store):
        """LIFE-03: only an employer's own feed is a live answer that a job is open."""
        store.upsert_jobs([job("j1")])
        store.s.flush()
        store.upsert_jobs([job("j1")])
        after = saved_in_db(store, "j1")
        assert after["lastSeen"] == iso(store.now)
        assert "lastConfirmedAt" not in after

    def test_nothing_moved_means_no_update_at_all(self, store):
        store.upsert_jobs([job("j1")])
        store.s.flush()
        store.upsert_jobs([job("j1")])  # lastSeen is now `store.now`
        store.s.flush()
        with statements() as sent:
            store.upsert_jobs([job("j1")])
            store.s.flush()
        assert updates(sent) == []

    def test_the_rows_are_read_in_one_query_not_one_each(self, store):
        jobs = [job(f"j{i}", channel="watchlist") for i in range(30)]
        store.upsert_jobs(jobs)
        store.s.flush()
        with statements() as sent:
            store.upsert_jobs([j.model_copy(deep=True) for j in jobs])
            store.s.flush()
        assert len(sent) <= 4  # the index, the rows, one UPDATE

    def test_the_session_reads_what_the_database_holds(self, store):
        """The rows in memory are stamped too, so a later read in the same unit of work agrees."""
        store.upsert_jobs([job("j1", channel="watchlist")])
        store.s.flush()
        store.upsert_jobs([job("j1", channel="watchlist")])
        assert stored(store, "j1").last_confirmed_at == iso(store.now)
        assert not store.s.dirty


class TestAMixedBatch:
    def test_new_changed_unchanged_and_copies_come_back_as_before(self, store):
        store.upsert_jobs([job("same", channel="watchlist"), job("edited"), job("keyed")])
        store.s.flush()
        batch = [
            job("same", channel="watchlist"),
            job("edited", description_md="Model the numbers, and now the forecasts too. " * 20),
            job("other-id", apply_url=job("keyed").apply_url),  # the saved job under another id: merges into it
            job("fresh"),
        ]
        got, new_ids = store.upsert_jobs(batch, run_ids={"board_search": "run-9"})
        assert [j.id for j in got] == ["same", "edited", "keyed", "fresh"]
        assert new_ids == {"fresh"}
        assert stored(store, "fresh").found_by.run_id == "run-9"
        assert "forecasts" in saved_in_db(store, "edited")["descriptionMd"]
        assert saved_in_db(store, "keyed")["lastSeen"] == iso(store.now)
        assert owned(store.s, JobRow, "other-id") is None
        assert saved_in_db(store, "same")["lastConfirmedAt"] == iso(store.now)

    def test_the_same_job_twice_in_one_batch_keeps_both_sightings(self, store):
        """A feed's sighting then a board's: the board's merge must start from the feed's stamp."""
        store.upsert_jobs([job("j1")])
        store.s.flush()
        board = job("j1", sources=[JobSource(channel="board_search", detail="another board", seen_at=OLD)])
        store.upsert_jobs([job("j1", channel="watchlist"), board])
        after = saved_in_db(store, "j1")
        assert after["lastConfirmedAt"] == iso(store.now)
        assert {s["detail"] for s in after["sources"]} == {"harbour", "another board"}

    def test_a_row_with_changes_not_yet_written_keeps_them(self, store):
        store.upsert_jobs([job("j1", channel="watchlist")])
        store.s.flush()
        row = owned(store.s, JobRow, "j1")
        row.data = {**row.data, "seenAt": OLD}  # changed in this unit of work, not flushed
        store.upsert_jobs([job("j1", channel="watchlist")])
        after = saved_in_db(store, "j1")
        assert after["seenAt"] == OLD
        assert after["lastConfirmedAt"] == iso(store.now)

    def test_a_new_job_found_twice_in_one_batch_is_one_job(self, store):
        got, new_ids = store.upsert_jobs([job("twin"), job("twin-2", apply_url=job("twin").apply_url)])
        assert [j.id for j in got] == ["twin", "twin"]
        assert new_ids == {"twin"}

    def test_previews_save_through_the_same_path(self, store):
        def preview() -> Job:  # a title the demo profile searches for, so the filters keep it
            over = {"title": "Machine Learning Engineer", "company": "Quayside Robotics", "preview_match": 0.7}
            return job("p1", status="preview", description_status="partial", **over)

        assert store.save_previews([preview()]) == 1
        store.s.flush()
        assert store.save_previews([preview()]) == 0
        assert saved_in_db(store, "p1")["lastSeen"] == iso(store.now)


class TestNarrowReads:
    def _seed(self, store: Store) -> None:
        store.upsert_jobs(
            [
                job("tagged", apply_url="https://www.boards.greenhouse.io/harbour/jobs/1/?utm_source=x"),
                job("no-link", apply_url=None),
                job("ats", ats=Ats(vendor="greenhouse", board_token="harbour", job_id="77")),
                job("closed-ats", status="closed", ats=Ats(vendor="greenhouse", board_token="harbour", job_id="78")),
            ]
        )
        store.s.flush()

    def test_known_apply_urls_is_the_same_set_as_reading_every_job(self, store):
        self._seed(store)
        every = {dedupe.canonical_url((r.data or {}).get("applyUrl")) for r in store.s.scalars(select(JobRow))} - {None}
        assert store.known_apply_urls() == every
        assert "https://boards.greenhouse.io/harbour/jobs/1" in every

    def test_ats_by_job_is_the_same_as_reading_every_job(self, store):
        self._seed(store)
        every = {
            r.id: Ats.model_validate(r.data["ats"])
            for r in store.s.scalars(select(JobRow).where(JobRow.status.not_in(("closed", "archived"))))
            if r.data.get("ats")
        }
        got = store.ats_by_job()
        assert got == every
        assert "ats" in got and "closed-ats" not in got

    def test_a_hidden_job_with_no_reason_is_not_a_near_miss(self, store):
        store.upsert_jobs(
            [
                job("near", status="hidden", hidden_reason=f"{filters.NEAR_MISS}: Data Analyst"),
                job("other", status="hidden", hidden_reason="Not in your places"),
                job("blank", status="hidden"),
            ]
        )
        store.s.flush()
        sample = [j.id for j in store.hidden_sample(limit=500)]
        assert sample[0] == "near"
        assert {"other", "blank"} <= set(sample[1:])
        assert store.count_near_misses() == 1

    def test_the_near_miss_sql_is_the_filters_reason_and_the_index_predicate(self):
        # 4 Dec (0025): three copies of one text — the filter's reason, the query, the index.
        import importlib.util
        from pathlib import Path

        assert f"'%{filters.NEAR_MISS}%'" in NEAR_MISS_SQL and "'" not in filters.NEAR_MISS
        path = Path(__file__).parents[1] / "migrations" / "versions" / "0025_jobs_hidden_indexes.py"
        spec = importlib.util.spec_from_file_location("m0025", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)  # type: ignore[union-attr]
        assert migration.NEAR_MISS_SQL == NEAR_MISS_SQL

    @pytest.mark.skipif(not os.environ.get("WERA_TEST_DATABASE_URL"), reason="needs the Postgres lane")
    def test_postgres_reads_the_near_misses_from_their_index(self, store):
        store.upsert_jobs([job(f"h{n}", status="hidden", hidden_reason="Not in your places") for n in range(50)])
        store.upsert_jobs([job("near", status="hidden", hidden_reason=f"{filters.NEAR_MISS}: Data Analyst")])
        store.s.flush()
        store.s.execute(text("SET LOCAL enable_seqscan = off"))  # a table this small would be scanned anyway
        query = select(JobRow.id).where(JobRow.status == "hidden", store._near_miss_clause()).order_by(JobRow.first_seen.desc())
        compiled = query.compile(store.s.get_bind())  # the tenancy filter is added on execute, not here
        plan = "\n".join(r[0] for r in store.s.connection().exec_driver_sql(f"EXPLAIN {compiled}", compiled.params))
        assert "ix_jobs_hidden_near" in plan, plan


class TestTheJobsList:
    def test_each_listed_job_is_the_job_as_scored(self, store):
        listed = store.list_jobs("new", possibly_closed=None)
        with_fit = set(store.s.scalars(select(FitReportRow.job_id)))
        rows = store.s.scalars(select(JobRow).where(JobRow.status == "new")).all()
        assert {j.id for j in listed} == {r.id for r in rows if r.id in with_fit}
        for item in listed:
            expected = store.scored(stored(store, item.id))
            assert item.model_copy(update={"learned": None}) == expected
        totals = [j.fit.total + (j.learned.adjustment if j.learned else 0) for j in listed]
        assert totals == sorted(totals, reverse=True)

    def test_the_list_costs_the_same_few_queries_however_many_jobs(self, store):
        store.list_jobs("new")  # settle once, so the counted call writes nothing
        store.s.flush()
        with statements() as sent:
            listed = store.list_jobs("new", possibly_closed=None)
        assert len(listed) >= 5
        assert len(sent) <= 12, [sql[:80] for sql, _ in sent]

    def test_the_meta_reads_previews_once(self, store):
        with statements() as sent:
            meta = store.shortlist_meta()
        assert meta.previews_total == len(store.list_previews())
        assert sum(1 for sql, params in sent if sql.startswith("SELECT jobs.") and '"preview"' in params) == 1


class TestCopiesAtScale:
    def test_700_new_jobs_against_2000_saved_for_one_employer_saves_under_5s(self, store):
        """20 Dec (Phase 2, Task 5): `_copy_of` normalised both titles for every saved job of the
        employer, per new job, and loaded and rebuilt each candidate row one at a time. Titles from ten
        words make nearly every pair a candidate (the worst case); this took 9+ s, ~2.5–3 s now."""
        import time

        words = ["analyst", "engineer", "graduate", "junior", "data", "finance", "risk", "ops", "platform", "client"]
        rnd = random.Random(3)
        title = lambda i: " ".join(rnd.sample(words, 4)) + f" {i}"  # noqa: E731
        store.upsert_jobs([job(f"saved-{i}", title=title(i), company="Monzo") for i in range(2000)])
        fresh = [job(f"new-{i}", title=title(10_000 + i), company="Monzo") for i in range(700)]
        started = time.perf_counter()
        store.upsert_jobs(fresh)
        assert time.perf_counter() - started < 5.0

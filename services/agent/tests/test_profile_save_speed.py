"""7 Dec (M27): a "where" change on an account with ~3,500 hidden jobs took 65–90 s.

Every hidden row was read with its description and every title embedded one Redis round trip at a
time (1,304 `MGET`s on 4 Dec), all while the profile row's lock was held. Now the titles go in one
batch, the jobs are read without their description first, and the profile row is written last.
"""

import fakeredis
import pytest
from sqlalchemy import event

from wera_agent.clock import iso
from wera_agent.db.models import JobRow
from wera_agent.db.session import owned
from wera_agent.domain import filters
from wera_agent.nodes import prefilter
from wera_agent.schemas.jobs import Job, JobSource, Location
from wera_agent.services.store import Store, save_job


class CountingRedis(fakeredis.FakeRedis):
    """fakeredis that counts the round trips that read vectors."""

    mgets = 0

    def mget(self, *args, **kwargs):  # noqa: ANN002, ANN003, ANN201 — redis-py's signature
        CountingRedis.mgets += 1
        return super().mget(*args, **kwargs)


@pytest.fixture
def vectors(monkeypatch):
    client = CountingRedis(server=fakeredis.FakeServer())
    CountingRedis.mgets = 0
    monkeypatch.setattr(prefilter, "_vectors", {})
    monkeypatch.setattr(prefilter, "_redis_down_until", [0.0])
    monkeypatch.setattr(prefilter, "_redis", lambda: client)
    return client


def a_job(store: Store, job_id: str, title: str, raw: str, *, status: str = "new", hidden_reason: str | None = None) -> Job:
    job = Job(
        id=job_id,
        dedupe_key=job_id,
        title=title,
        company="Acme",
        location=Location(city=raw.split(",")[0], raw=raw),
        remote="onsite",
        description_md="We build things that matter, carefully and together. " * 20,
        description_status="full",
        apply_url=f"https://boards.greenhouse.io/acme/jobs/{abs(hash(job_id)) % 10**8:08d}",
        sources=[JobSource(channel="watchlist", detail="acme", seen_at=iso(store.now))],
        language="en",
        status=status,
        hidden_reason=hidden_reason,
        first_seen=iso(store.now),
        last_seen=iso(store.now),
    )
    save_job(store.s, job)
    return job


@pytest.fixture
def london(store):
    profile = store.get_profile().model_copy(
        update={
            "titles": ["Graduate Software Engineer"],
            "exclude": [],
            "countries": ["GB"],
            "locations": ["London, UK"],
            "city_scope": "only",
        }
    )
    store.put_profile(profile)
    return profile


def a_watched_board(store: Store, profile, count: int) -> list[str]:
    """`count` vacancies hidden for their title, each with the reason today's filters give it."""
    ids = []
    for i in range(count):
        job = a_job(store, f"job-board-{i}", f"Retail Store Assistant {i}", "London, UK", status="hidden")
        job.hidden_reason = filters.hidden_reason(job, profile, store.now)
        assert job.hidden_reason
        save_job(store.s, job)
        ids.append(job.id)
    store.s.flush()
    return ids


class TestAWhereChangeIsQuick:
    def test_every_title_is_embedded_in_one_batch(self, store, london, vectors):
        a_watched_board(store, london, 200)
        CountingRedis.mgets = 0
        store.put_profile(london.model_copy(update={"countries": ["CH"], "locations": []}))
        # One batch for the hidden jobs and one for the new ones — not one a title.
        assert CountingRedis.mgets <= 2

    def test_the_outcome_is_the_same_as_reading_every_job_in_full(self, store, london, vectors):
        board = a_watched_board(store, london, 30)
        a_job(
            store,
            "job-zrh",
            "Graduate Software Engineer",
            "Zürich",
            status="hidden",
            hidden_reason="Location isn't in your search: Zürich",
        )
        a_job(store, "job-ldn", "Graduate Software Engineer", "London, UK")
        store.s.flush()

        store.put_profile(london.model_copy(update={"countries": ["CH"], "locations": []}))

        status = {i: owned(store.s, JobRow, i).status for i in ("job-zrh", "job-ldn", *board)}
        assert status.pop("job-zrh") == "new"  # read in full, brought back
        assert status.pop("job-ldn") == "hidden"
        assert set(status.values()) == {"hidden"}  # settled without their descriptions, untouched
        back = store._job(owned(store.s, JobRow, "job-zrh"))
        assert back.description_md and back.hidden_reason is None

    def test_a_job_read_without_its_description_still_parses(self, store, london):
        a_job(store, "job-a", "Retail Store Assistant", "Leeds, UK", status="hidden", hidden_reason="x")
        store.s.flush()
        light = dict(store._jobs_without_description("hidden"))["job-a"]
        assert light.description_md is None and light.description_view is None
        assert light.title == "Retail Store Assistant" and light.location.raw == "Leeds, UK"

    def test_the_profile_row_is_written_after_the_jobs(self, store, london, monkeypatch):
        """Its UPDATE holds the row lock to the commit, so it goes last."""
        order: list[str] = []
        real = store.refilter_where

        def refilter(profile=None):  # noqa: ANN001, ANN202
            order.append("jobs")
            assert owned(store.s, type(store._profile_row())).data["countries"] == ["GB"]  # not yet written
            return real(profile)

        monkeypatch.setattr(store, "refilter_where", refilter)
        store.put_profile(london.model_copy(update={"countries": ["CH"], "locations": []}))
        assert order == ["jobs"] and store.get_profile().countries == ["CH"]

    def test_the_changed_jobs_are_written_in_one_batch(self, store, london, vectors):
        """Brought back (status and data) and reworded (data alone), side by side by id: the flush
        sent them one round trip each, alternating between the two shapes (5.2 s on 7 Dec)."""
        for i in range(10):
            a_job(
                store,
                f"job-{i}a",
                "Graduate Software Engineer",
                "Zürich",
                status="hidden",
                hidden_reason="Location isn't in your search: Zürich",
            )
            a_job(store, f"job-{i}b", "Graduate Software Engineer", "Paris", status="hidden", hidden_reason="An old reason")
        store.s.flush()
        updates: list[int] = []

        def count(_conn, _cursor, statement, params, _context, executemany):  # noqa: ANN001, ANN202
            if statement.startswith("UPDATE jobs"):
                updates.append(len(params) if executemany else 1)

        engine = store.s.get_bind()
        event.listen(engine, "before_cursor_execute", count)
        try:
            store.put_profile(london.model_copy(update={"countries": ["CH"], "locations": []}))
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert owned(store.s, JobRow, "job-0a").status == "new"
        assert owned(store.s, JobRow, "job-0b").data["hiddenReason"] != "An old reason"
        # The 20 in one batch; then the seeded London job on the list, hidden by the new-jobs pass.
        assert updates == [20, 1]

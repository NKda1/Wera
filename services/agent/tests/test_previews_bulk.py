"""Previews read in bulk, and previews outside the person's places (23 Nov, SRCH-26, SRCH-32, MATCH-01).

"Read the best 5 / 10 / 20" and "Read selected" read many previews as one run, with progress, the
day's scoring limit and the week's budget, as the person asked for them: never hidden for where they
are and no fit bar. A lead the filters hide only for where it is is kept as a preview, tagged outside
the person's places, behind a switch that is on by default; a search's own reads skip them unless it
is on, and take them only after the ones in the person's places.
"""

import dataclasses

import httpx
import respx

from wera_agent import tasks
from wera_agent.db.models import JobRow
from wera_agent.db.session import owned, transaction
from wera_agent.domain import filters
from wera_agent.graphs import preview_reads, search_pipeline
from wera_agent.schemas.settings import SettingsPatch
from wera_agent.services.store import Store
from wera_agent.sources import normalise
from wera_agent.sources.firecrawl_search import SearchCaps

from .test_previews import LARKSPUR, evidence, lead, live, serper_finds, tracked  # noqa: F401 — fixtures
from .test_search_pipeline import world  # noqa: F401 — a fixture

FENWICK, SALTIRE, BRACKENBURY = "job-preview-fenwick", "job-preview-saltire", "job-preview-brackenbury"


def where(**update) -> None:
    """The profile's "where", saved as it is (no refilter: previews are judged as they are listed)."""
    with transaction() as session:
        store = Store(session)
        store._profile_row().data = store.get_profile().model_copy(update=update).model_dump(mode="json")


def switch(on: bool) -> None:
    with transaction() as session:
        Store(session).put_settings(SettingsPatch(show_previews_outside_places=on))


def status(job_id: str) -> str:
    with transaction() as session:
        return owned(session, JobRow, job_id).status


def finished(api, run_id: str) -> dict:
    tasks.drain(timeout=60)
    return api.ok("GET", f"/intake/runs/{run_id}")


class TestOutsideYourPlaces:
    def test_a_lead_hidden_only_for_where_it_is_is_kept_and_tagged(self, store):
        where(countries=["GB"], locations=["London"], city_scope="only")
        manchester = dataclasses.replace(lead(company="Northern Ltd", i=11), location="Manchester, UK")
        jobs = [
            normalise.from_lead(manchester, "adzuna", "gb", store.now, match=0.9),
            normalise.from_lead(lead(company="London Ltd", i=12), "adzuna", "gb", store.now, match=0.5),
        ]
        assert store.save_previews(jobs) == 2
        listed = {j.company: j for j in store.list_previews()}
        assert listed["Northern Ltd"].outside_places is True and listed["Northern Ltd"].status == "preview"
        assert listed["London Ltd"].outside_places is None
        # In the person's places first, whatever the match.
        order = [j.company for j in store.list_previews() if j.company in ("Northern Ltd", "London Ltd")]
        assert order == ["London Ltd", "Northern Ltd"]

    def test_every_other_rule_still_drops_it(self, store):
        where(countries=["GB"], locations=["London"], city_scope="only", exclude=["Payments"])

        def manchester(title: str, i: int):
            return normalise.from_lead(
                dataclasses.replace(lead(title, company=f"Dropped {i}", i=i), location="Manchester, UK"),
                "adzuna",
                "gb",
                store.now,
            )

        jobs = [
            manchester("Senior Software Engineer", 21),  # too senior
            manchester("Payments Software Engineer", 22),  # an excluded word
            manchester("Graduate Software Engineer - Visa Sponsorship Opportunity", 23),  # a paid scheme
        ]
        assert store.save_previews(jobs) == 0
        assert not [j for j in store.list_previews(outside=True) if j.company.startswith("Dropped")]

    def test_switched_off_they_leave_the_list_and_its_count(self, store):
        where(countries=["GB"], locations=["London"], city_scope="only")  # Dublin's and Amsterdam's are outside
        meta = store.shortlist_meta()
        assert (meta.previews_total, meta.previews_outside, meta.show_previews_outside_places) == (4, 2, True)
        assert {j.id for j in meta.previews if j.outside_places} == {SALTIRE, BRACKENBURY}
        store.put_settings(SettingsPatch(show_previews_outside_places=False))
        meta = store.shortlist_meta()
        assert (meta.previews_total, meta.previews_outside, meta.show_previews_outside_places) == (2, 2, False)
        assert {j.id for j in meta.previews} == {LARKSPUR, FENWICK}
        assert store.get_settings().show_previews_outside_places is False  # remembered

    def test_the_switch_is_on_unless_turned_off(self, api):
        assert api.ok("GET", "/settings")["showPreviewsOutsidePlaces"] is True
        assert api.ok("PUT", "/settings", {"showPreviewsOutsidePlaces": False})["showPreviewsOutsidePlaces"] is False
        assert api.ok("GET", "/settings")["showPreviewsOutsidePlaces"] is False


class TestReadingOneYouChose:
    def test_not_hidden_for_where_it_is(self, api):
        where(countries=["DE"], locations=[], city_scope="first")  # London is outside
        got = api.ok("POST", f"/jobs/{LARKSPUR}/read")
        assert got["job"]["id"] == LARKSPUR and got["job"]["status"] == "new"

    def test_but_hidden_for_an_excluded_word(self, api):
        where(countries=["DE"], locations=[], city_scope="first", exclude=["Payments"])
        got = api.ok("POST", f"/jobs/{LARKSPUR}/read")
        assert "job" not in got and got["hiddenReason"].startswith("Title contains an excluded term")

    def test_the_rule_without_places(self, store):
        where(countries=["DE"], locations=[], city_scope="first")
        job = store._job(store._job_row(LARKSPUR))
        assert filters.is_place_reason(filters.hidden_reason(job, store.get_profile(), store.now))
        assert filters.hidden_reason(job, store.get_profile(), store.now, places=False) is None


class TestReadingInBulk:
    def test_the_best_n_in_your_places_first_as_a_run(self, api):
        # Dublin's (0.74) is outside; Amsterdam's (0.66) is in, so it comes first though a worse match.
        where(countries=["GB", "NL"], locations=["London", "Amsterdam"], city_scope="only")
        run_id = api.ok("POST", "/jobs/previews/read", {"best": 3})["runIds"][0]
        run = finished(api, run_id)
        assert run["channel"] == "read_previews" and run["status"] == "succeeded"
        tally = run["previews"]
        assert tally["read"] == 3 and tally["added"] + tally["underBar"] + tally["unscored"] == 3
        assert run["newJobs"] == 3 and run["log"][-1]["message"].startswith("Read 3: ")
        assert [status(i) for i in (LARKSPUR, FENWICK, SALTIRE, BRACKENBURY)] == ["new", "new", "preview", "new"]
        for job_id in (LARKSPUR, FENWICK, BRACKENBURY):
            assert api.ok("GET", f"/jobs/{job_id}")["foundBy"]["runId"] == run_id  # found by this run

    def test_outside_places_come_after_and_a_chosen_one_isnt_hidden_for_it(self, api):
        where(countries=["GB"], locations=["London"], city_scope="only")
        run_id = api.ok("POST", "/jobs/previews/read", {"best": 3})["runIds"][0]
        assert finished(api, run_id)["previews"]["read"] == 3
        # London's two, then Dublin's — outside, read because the person asked, and on the list.
        assert [status(i) for i in (LARKSPUR, FENWICK, SALTIRE, BRACKENBURY)] == ["new", "new", "new", "preview"]

    def test_switched_off_best_n_leaves_outside_places_alone(self, api):
        where(countries=["GB"], locations=["London"], city_scope="only")
        switch(False)
        run_id = api.ok("POST", "/jobs/previews/read", {"best": 4})["runIds"][0]
        assert finished(api, run_id)["previews"]["read"] == 2
        assert [status(i) for i in (SALTIRE, BRACKENBURY)] == ["preview", "preview"]

    def test_ids_reads_exactly_those(self, api):
        run_id = api.ok("POST", "/jobs/previews/read", {"ids": [BRACKENBURY, FENWICK, "job-nope"]})["runIds"][0]
        assert finished(api, run_id)["previews"]["read"] == 2
        assert [status(i) for i in (LARKSPUR, FENWICK, SALTIRE, BRACKENBURY)] == ["preview", "new", "preview", "new"]

    def test_the_daily_limit_stops_it_with_its_reason(self, api, monkeypatch):
        monkeypatch.setattr(Store, "score_allowance", lambda _self: 1)
        run_id = api.ok("POST", "/jobs/previews/read", {"best": 4})["runIds"][0]
        run = finished(api, run_id)
        assert run["previews"]["read"] == 1 and run["status"] == "partial"
        assert run["errors"][0]["code"] == "DAILY_CAP" and "scoring limit" in run["errors"][0]["message"]
        assert [status(i) for i in (LARKSPUR, FENWICK)] == ["new", "preview"]

    def test_a_spent_limit_refuses_before_anything_starts(self, api, monkeypatch):
        monkeypatch.setattr(Store, "score_allowance", lambda _self: 0)
        assert api.code("POST", "/jobs/previews/read", {"best": 5}) == "DAILY_CAP"

    def test_one_at_a_time_while_a_run_goes(self, api):
        with transaction() as session:
            Store(session)._start_scoring_run("score_more")
        assert api.code("POST", "/jobs/previews/read", {"best": 5}) == "RUN_ACTIVE"

    def test_the_request_says_which(self, api):
        assert api.code("POST", "/jobs/previews/read", {}) == "VALIDATION"
        assert api.code("POST", "/jobs/previews/read", {"best": 21}) == "VALIDATION"
        assert api.code("POST", "/jobs/previews/read", {"best": 2, "ids": [LARKSPUR]}) == "VALIDATION"

    def test_live_lookups_through_the_reserve_and_never_a_tracked_link(self, api, live, monkeypatch):  # noqa: F811
        mock, scored = live
        lookup = serper_finds(mock)  # no original found: each scored on its summary
        made: list[bool] = []
        from wera_agent.sources import serper as serper_module

        real = serper_module.Serper.__init__

        def init(self, *a, lookups=False, **kw):
            made.append(lookups)
            real(self, *a, lookups=lookups, **kw)

        monkeypatch.setattr(serper_module.Serper, "__init__", init)
        run_id = api.ok("POST", "/jobs/previews/read", {"best": 2})["runIds"][0]
        run = finished(api, run_id)
        assert run["previews"]["read"] == 2 and sorted(scored) == sorted([LARKSPUR, FENWICK])
        assert made == [True] and lookup.call_count == 2
        assert not tracked(mock)

    def test_said(self):
        tally = preview_reads.PreviewReadTally(read=10, added=7, under_bar=2, unread=1)
        assert preview_reads.said(tally) == "Read 10: 7 added to your list, 2 under your bar, 1 couldn't be read"


class TestASearchsOwnReads:
    def _run(self, world, monkeypatch) -> list[str]:  # noqa: F811
        monkeypatch.setattr(search_pipeline.feeds, "skipped", lambda *_a, **_k: "off")
        judged: list[str] = []
        real = search_pipeline.intake.judge

        def judging(jobs, **kw):
            judged.extend(j.id for j in jobs)
            return real(jobs, **kw)

        monkeypatch.setattr(search_pipeline.intake, "judge", judging)
        world.answers({1: []})
        with transaction() as session:
            store = Store(session)
            store.save_previews([normalise.from_lead(lead(company="Old Kent Ltd", i=31), "adzuna", "gb", store.now, match=0.5)])
        with respx.mock(assert_all_called=False) as mock:
            mock.route(host__regex=r"(^|\.)(adzuna\.[a-z.]+|jobviewtrack\.com)$").mock(return_value=httpx.Response(200))
            search_pipeline.run({}, now=1_762_850_000_000, caps=SearchCaps(), mode="more")
            assert not tracked(mock)
        return judged

    def test_skip_outside_places_with_the_switch_off(self, world, monkeypatch):  # noqa: F811
        # Moved to Leeds, the demo's two London previews are outside, though in a ticked country.
        where(countries=["GB"], locations=["London"], city_scope="only")
        with transaction() as session:
            store = Store(session)
            for job_id in (LARKSPUR, FENWICK):
                job = store._job(store._job_row(job_id))
                job.location = job.location.model_copy(update={"city": "Leeds", "raw": "Leeds, UK"})
                from wera_agent.services.store import save_job

                save_job(session, job)
        switch(False)
        judged = self._run(world, monkeypatch)
        assert LARKSPUR not in judged and FENWICK not in judged
        assert [status(i) for i in (LARKSPUR, FENWICK)] == ["preview", "preview"]

    def test_with_the_switch_on_a_search_still_leaves_them_for_the_person(self, world, monkeypatch):  # noqa: F811
        """23 Nov: a search's own reads never take one outside the person's places — the location rule
        would hide it once scored, spending a lookup; the person reads those themselves."""
        where(countries=["GB"], locations=["London"], city_scope="only")
        with transaction() as session:
            store = Store(session)
            for job_id in (LARKSPUR, FENWICK):
                job = store._job(store._job_row(job_id))
                job.location = job.location.model_copy(update={"city": "Leeds", "raw": "Leeds, UK"})
                from wera_agent.services.store import save_job

                save_job(session, job)
        judged = self._run(world, monkeypatch)
        assert LARKSPUR not in judged and FENWICK not in judged
        assert [status(i) for i in (LARKSPUR, FENWICK)] == ["preview", "preview"]

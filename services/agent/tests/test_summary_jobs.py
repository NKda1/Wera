"""Summary-only jobs (23 Nov, MATCH-04, G1/G2): a pack is drafted from the ad, not a job API's summary.

Approving a job WERA holds only a 265–500-character summary of first looks once for the employer's
own ad: found, it is read and re-scored, then drafted; not found, `409 FULL_AD_NEEDED` with the
summary, and nothing is drafted. `POST /jobs/{id}/description` takes the ad pasted (checked like a
pasted import, then full and re-scored), or `anyway`, which drafts from the summary and marks the
pack `fromSummary` — and on that pack, a paste or "Find the full ad" redrafts. The job API's tracked
link is never requested (SRCH-32).
"""

import pytest
from sqlalchemy import select

from wera_agent.api import routes
from wera_agent.db.models import ApplicationRow, JobRow
from wera_agent.db.session import owned, transaction
from wera_agent.services.store import Store

from .test_previews import LARKSPUR, ORIGINAL, evidence, live, serper_finds, tracked  # noqa: F401 — fixtures

HARBOUR = "job-harbour-de"  # a demo job from an alert email: a card with no description at all
AD = (
    "Graduate Data Engineer, Harbour Analytics, London.\n\n"
    "## The role\nYou'll build the batch and streaming pipelines behind our analytics products, in Python and SQL, "
    "on a small data platform team with a mentor for your first year.\n\n"
    "## You have\n- Python and SQL\n- Some Airflow or dbt\n- A degree in a quantitative subject\n\n"
    "## How to apply\nSend your CV and a short note on a data project you're proud of."
)


@pytest.fixture
def no_drafting(monkeypatch) -> list[tuple[str, dict]]:
    """Live tests have no model: the pack the approve sets off is recorded, not drafted."""
    started: list[tuple[str, dict]] = []

    async def advance(job_id: str, resume: dict) -> None:
        started.append((job_id, resume))

    monkeypatch.setattr(routes, "advance", advance)
    return started


def application(job_id: str) -> ApplicationRow | None:
    with transaction() as session:
        row = session.scalars(select(ApplicationRow).where(ApplicationRow.job_id == job_id)).first()
        if row is not None:
            session.expunge(row)
        return row


def scored_today() -> int:
    with transaction() as session:
        return Store(session).scored_today()


def summary_lead(api, mock) -> dict:
    """LARKSPUR read with no original: on the shortlist, scored rough on its Adzuna summary."""
    serper_finds(mock)
    job = api.ok("POST", f"/jobs/{LARKSPUR}/read")["job"]
    assert job["status"] == "new" and job["descriptionStatus"] == "partial"
    return job


class TestApprovingASummaryJob:
    def test_found_means_read_rescore_then_draft(self, api, live, no_drafting):  # noqa: F811
        mock, scored = live
        summary_lead(api, mock)
        lookup = serper_finds(mock, ORIGINAL)  # respx keeps one route per pattern: the read's call is on it
        job = api.ok("POST", f"/jobs/{LARKSPUR}/decision", {"action": "approve"})
        assert lookup.call_count == 2 and scored == [LARKSPUR, LARKSPUR]  # the summary's score, then the ad's
        assert job["status"] == "in_application" and job["descriptionStatus"] == "full" and job["applyUrl"] == ORIGINAL
        assert job["fit"]["roughOnly"] is False
        assert [j for j, _ in no_drafting] == [LARKSPUR]
        app = api.ok("GET", f"/applications/{application(LARKSPUR).id}")
        assert app["fromSummary"] is False
        assert not tracked(mock)

    def test_not_found_answers_409_with_the_summary_and_drafts_nothing(self, api, live, no_drafting):  # noqa: F811
        mock, scored = live
        lead = summary_lead(api, mock)
        lookup = serper_finds(mock)
        status, body = api("POST", f"/jobs/{LARKSPUR}/decision", {"action": "approve"})
        assert status == 409 and body["error"]["code"] == "FULL_AD_NEEDED"
        assert body["error"]["fields"]["summary"] == lead["descriptionMd"][:800]
        assert lookup.call_count == 2 and no_drafting == [] and application(LARKSPUR) is None
        with transaction() as session:
            assert owned(session, JobRow, LARKSPUR).status == "new"
        # One lookup a day: asking again goes straight to the question.
        assert api.code("POST", f"/jobs/{LARKSPUR}/decision", {"action": "approve"}) == "FULL_AD_NEEDED"
        assert lookup.call_count == 2 and not tracked(mock)

    def test_a_preview_read_with_no_original_is_kept_and_the_ad_asked_for(self, api, live, no_drafting):  # noqa: F811
        """The read and its score are committed before the 409, so pasting next builds on them."""
        mock, scored = live
        lookup = serper_finds(mock)
        assert api.code("POST", f"/jobs/{LARKSPUR}/decision", {"action": "approve"}) == "FULL_AD_NEEDED"
        assert lookup.call_count == 1 and scored == [LARKSPUR] and no_drafting == []
        with transaction() as session:
            assert owned(session, JobRow, LARKSPUR).status == "new"
        assert not tracked(mock)

    def test_a_tracked_link_is_never_requested(self, api, live, no_drafting):  # noqa: F811
        mock, _ = live
        summary_lead(api, mock)
        serper_finds(mock)
        api("POST", f"/jobs/{LARKSPUR}/decision", {"action": "approve"})
        api.ok("POST", f"/jobs/{LARKSPUR}/description", {"anyway": True})
        assert not tracked(mock)


class TestTheFullAd:
    """In the demo, which looks nothing up (DEMO-02): the alert card's job has no description."""

    def test_the_demo_asks_for_it(self, api):
        status, body = api("POST", f"/jobs/{HARBOUR}/decision", {"action": "approve"})
        assert status == 409 and body["error"]["code"] == "FULL_AD_NEEDED" and application(HARBOUR) is None

    def test_pasted_means_full_rescored_and_drafted(self, api, drafted):
        before = scored_today()
        job = api.ok("POST", f"/jobs/{HARBOUR}/description", {"text": AD})
        assert job["status"] == "in_application" and job["descriptionStatus"] == "full" and job["descriptionSource"] == "pasted"
        assert scored_today() == before + 1  # re-scored on the ad
        drafted()
        app = api.ok("GET", f"/applications/{application(HARBOUR).id}")
        assert app["status"] == "ready_for_review" and app["fromSummary"] is False

    def test_a_paste_is_checked_like_an_import(self, api, demo_cv):
        assert api.code("POST", f"/jobs/{HARBOUR}/description", {"text": "Python, SQL, London."}) == "TOO_SHORT"
        own = "\n".join(b.text for r in demo_cv.experience for b in r.bullets)
        assert api.code("POST", f"/jobs/{HARBOUR}/description", {"text": own}) == "LOOKS_LIKE_CV"
        assert api.code("POST", f"/jobs/{HARBOUR}/description", {}) == "VALIDATION"
        assert application(HARBOUR) is None

    def test_anyway_drafts_a_pack_marked_from_summary(self, api, drafted):
        job = api.ok("POST", f"/jobs/{HARBOUR}/description", {"anyway": True})
        assert job["status"] == "in_application" and job["descriptionStatus"] != "full"
        drafted()
        app = api.ok("GET", f"/applications/{application(HARBOUR).id}")
        assert app["status"] == "ready_for_review" and app["fromSummary"] is True
        assert app["summaryChars"] == 0

    def test_on_that_pack_a_paste_redrafts_it_from_the_ad(self, api, drafted):
        api.ok("POST", f"/jobs/{HARBOUR}/description", {"anyway": True})
        drafted()
        app_id = application(HARBOUR).id
        # "Find the full ad" first: the demo finds nothing, so nothing changes.
        assert api.code("POST", f"/jobs/{HARBOUR}/description", {"find": True}) == "FULL_AD_NEEDED"
        assert api.ok("GET", f"/applications/{app_id}")["status"] == "ready_for_review"
        api.ok("POST", f"/jobs/{HARBOUR}/description", {"text": AD})
        assert api.ok("GET", f"/applications/{app_id}")["status"] == "drafting"
        drafted()
        app = api.ok("GET", f"/applications/{app_id}")
        assert app["status"] == "ready_for_review" and app["fromSummary"] is False

    def test_a_job_read_in_full_later_keeps_its_pack_marked(self, api, drafted):
        """The mark is the draft's: a search finding the ad later doesn't make the pack any better."""
        api.ok("POST", f"/jobs/{HARBOUR}/description", {"anyway": True})
        drafted()
        with transaction() as session:
            store = Store(session)
            job = store._job(store._job_row(HARBOUR))
            job.description_md, job.description_status = AD, "full"
            from wera_agent.services.store import save_job

            save_job(session, job)
        assert api.ok("GET", f"/applications/{application(HARBOUR).id}")["fromSummary"] is True
        with transaction() as session:
            assert [a.job_id for a, _ in Store(session).summary_packs()] == [HARBOUR]

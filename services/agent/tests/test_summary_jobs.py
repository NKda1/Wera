"""Summary-only jobs (23 Nov, MATCH-04, G1/G2): a pack is drafted from the ad where WERA can find it.

Approving a job WERA holds only a 265–500-character summary of first looks once for the employer's
own ad (once a day): found, it is read and re-scored, then drafted. 6 Dec: not found, it is drafted
from the summary all the same — no `409 FULL_AD_NEEDED`, no question — and the pack is marked
`fromSummary`, so Review offers "Find the full ad" and "Paste it", either of which redrafts.
`POST /jobs/{id}/description` takes the ad pasted (checked like a pasted import, then full and
re-scored). The job API's tracked link is never requested (SRCH-32).
"""

import pytest
from sqlalchemy import select

from wera_agent.api import routes
from wera_agent.db.models import ApplicationRow
from wera_agent.db.session import transaction
from wera_agent.services.store import FROM_SUMMARY_KEY, Store, get_kv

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


def marked_from_summary(job_id: str) -> bool | None:
    """The draft's own mark (`Store._mark_drafted_from`), read while the pack is still drafting."""
    with transaction() as session:
        return get_kv(session, f"{FROM_SUMMARY_KEY}{application(job_id).id}")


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

    def test_not_found_drafts_from_the_summary_marked_so(self, api, live, no_drafting):  # noqa: F811
        """6 Dec: the lookup still goes first; finding nothing no longer stops the approve."""
        mock, scored = live
        summary_lead(api, mock)
        lookup = serper_finds(mock)
        job = api.ok("POST", f"/jobs/{LARKSPUR}/decision", {"action": "approve"})
        assert lookup.call_count == 2 and scored == [LARKSPUR]  # looked, found nothing, not re-scored
        assert job["status"] == "in_application" and job["descriptionStatus"] == "partial"
        assert [j for j, _ in no_drafting] == [LARKSPUR]
        assert marked_from_summary(LARKSPUR) is True
        assert not tracked(mock)

    def test_looked_for_today_means_no_second_lookup(self, api, live, no_drafting):  # noqa: F811
        mock, _ = live
        summary_lead(api, mock)
        lookup = serper_finds(mock)
        with transaction() as session:
            Store(session)._note_lookup(LARKSPUR)
        job = api.ok("POST", f"/jobs/{LARKSPUR}/decision", {"action": "approve"})
        assert lookup.call_count == 1 and job["status"] == "in_application"  # only the read's lookup
        assert marked_from_summary(LARKSPUR) is True

    def test_a_preview_read_with_no_original_is_drafted_from_its_summary(self, api, live, no_drafting):  # noqa: F811
        mock, scored = live
        lookup = serper_finds(mock)
        job = api.ok("POST", f"/jobs/{LARKSPUR}/decision", {"action": "approve"})
        assert lookup.call_count == 1 and scored == [LARKSPUR]  # the read was its lookup
        assert job["status"] == "in_application" and job["descriptionStatus"] == "partial"
        assert [j for j, _ in no_drafting] == [LARKSPUR] and marked_from_summary(LARKSPUR) is True
        assert not tracked(mock)

    def test_a_tracked_link_is_never_requested(self, api, live, no_drafting):  # noqa: F811
        mock, _ = live
        summary_lead(api, mock)
        serper_finds(mock)
        api.ok("POST", f"/jobs/{LARKSPUR}/decision", {"action": "approve"})
        assert not tracked(mock)


class TestTheFullAd:
    """In the demo, which looks nothing up (DEMO-02): the alert card's job has no description."""

    def test_approving_drafts_a_pack_marked_from_summary(self, api, drafted):
        job = api.ok("POST", f"/jobs/{HARBOUR}/decision", {"action": "approve"})
        assert job["status"] == "in_application" and job["descriptionStatus"] != "full"
        drafted()
        app = api.ok("GET", f"/applications/{application(HARBOUR).id}")
        assert app["status"] == "ready_for_review" and app["fromSummary"] is True
        assert app["summaryChars"] == 0

    def test_approving_the_top_n_drafts_summary_jobs_too(self, api, drafted):
        """The Jobs screen's "Approve top N" is one approve each: a summary-only job is no longer skipped."""
        for job_id in ("job-fernhill-mle", HARBOUR):
            assert api.ok("POST", f"/jobs/{job_id}/decision", {"action": "approve"})["status"] == "in_application"
        drafted()
        apps = [api.ok("GET", f"/applications/{application(j).id}") for j in ("job-fernhill-mle", HARBOUR)]
        assert [a["status"] for a in apps] == ["ready_for_review", "ready_for_review"]
        assert [a["fromSummary"] for a in apps] == [False, True]

    def test_find_on_a_job_not_yet_approved_is_an_approve(self, api, drafted):
        job = api.ok("POST", f"/jobs/{HARBOUR}/description", {"find": True})
        assert job["status"] == "in_application"
        drafted()
        assert api.ok("GET", f"/applications/{application(HARBOUR).id}")["fromSummary"] is True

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
        # 6 Dec: "draft from the summary anyway" is gone; an approve does that unasked.
        assert api.code("POST", f"/jobs/{HARBOUR}/description", {"anyway": True}) == "VALIDATION"
        assert application(HARBOUR) is None

    def test_on_that_pack_a_paste_redrafts_it_from_the_ad(self, api, drafted):
        api.ok("POST", f"/jobs/{HARBOUR}/decision", {"action": "approve"})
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
        api.ok("POST", f"/jobs/{HARBOUR}/decision", {"action": "approve"})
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

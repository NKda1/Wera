"""The tracker's dates (TRK-02, TRK-04, 23 Nov): applied, follow-up and interview."""

from wera_agent import clock
from wera_agent.clock import iso, parse_ms
from wera_agent.services.demo_data import DAY


def by_status(api, status: str) -> dict:
    return next(a for a in api.ok("GET", "/applications")["items"] if a["status"] == status)


class TestAppliedDate:
    def test_marking_submitted_keeps_the_date_given_and_follows_up_a_week_on(self, api):
        app = by_status(api, "approved")
        applied = iso(clock.now_ms() - 3 * DAY)
        out = api.ok("PATCH", f"/applications/{app['id']}", {"status": "submitted", "submittedAt": applied})
        assert out["submittedAt"] == applied
        # A week after the day they applied, not after today: four days from now.
        assert parse_ms(out["followUpAt"]) == parse_ms(applied) + 7 * DAY

    def test_without_a_date_it_is_today(self, api):
        app = by_status(api, "approved")
        out = api.ok("PATCH", f"/applications/{app['id']}", {"status": "submitted"})
        assert out["submittedAt"] == iso(clock.now_ms())
        assert parse_ms(out["followUpAt"]) == clock.now_ms() + 7 * DAY

    def test_an_applied_date_in_the_future_is_refused(self, api):
        app = by_status(api, "approved")
        body = {"status": "submitted", "submittedAt": iso(clock.now_ms() + 3 * DAY)}
        assert api.code("PATCH", f"/applications/{app['id']}", body) == "VALIDATION"
        assert by_status(api, "approved")["id"] == app["id"]

    def test_the_applied_date_can_be_corrected_only_once_there_is_one(self, api):
        submitted = by_status(api, "submitted")
        earlier = iso(clock.now_ms() - 10 * DAY)
        assert api.ok("PATCH", f"/applications/{submitted['id']}", {"submittedAt": earlier})["submittedAt"] == earlier
        approved = by_status(api, "approved")
        assert api.code("PATCH", f"/applications/{approved['id']}", {"submittedAt": earlier}) == "INVALID_STATE"


class TestInterviewDate:
    def test_set_shown_and_cleared(self, api):
        app = by_status(api, "submitted")
        # The web sends `toISOString()`; any offset is kept as UTC with milliseconds.
        out = api.ok("PATCH", f"/applications/{app['id']}", {"interviewAt": "2026-12-01T14:30:00+01:00"})
        assert out["interviewAt"] == "2026-12-01T13:30:00.000Z"
        assert api.ok("GET", f"/applications/{app['id']}")["interviewAt"] == out["interviewAt"]
        # Absent leaves it alone; an explicit null clears it.
        assert api.ok("PATCH", f"/applications/{app['id']}", {"notes": "Panel of three"})["interviewAt"] == out["interviewAt"]
        assert "interviewAt" not in api.ok("PATCH", f"/applications/{app['id']}", {"interviewAt": None})

    def test_a_date_that_isnt_one_is_refused(self, api):
        app = by_status(api, "submitted")
        assert api.code("PATCH", f"/applications/{app['id']}", {"interviewAt": "next Tuesday"}) == "VALIDATION"
        assert api.code("PATCH", f"/applications/{app['id']}", {"followUpAt": "soon"}) == "VALIDATION"

    def test_the_demo_interview_has_its_date(self, api):
        app = by_status(api, "interview")
        assert parse_ms(app["interviewAt"]) == clock.now_ms() + 2 * DAY

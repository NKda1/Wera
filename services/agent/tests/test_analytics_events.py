"""15 Dec (M46): the funnel events sent to PostHog (`analytics_events`), and the Feedback button.

The sender is tested against a respx stand-in for PostHog's `/batch/`: the payload's shape, the hashed
id, nothing personal in it, and every way it does nothing (no key, demo mode, the local account, a
rollback). The hooks are tested through the API with the sender replaced by a list.
"""

import hashlib

import httpx
import pytest
import respx
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from wera_agent import analytics_events
from wera_agent.db.models import FeedbackRow
from wera_agent.db.session import transaction
from wera_agent.services import erase
from wera_agent.settings import get_settings
from wera_agent.tenancy import LOCAL

from .conftest import TOKEN
from .test_accounts import as_account, give_a_cv_and_profile

KEY = "phc_test_project_key"
BATCH = "https://eu.i.posthog.com/batch/"


@pytest.fixture
def posthog(monkeypatch):
    """A project key and demo mode off: the sender is live, against respx."""
    monkeypatch.setenv("POSTHOG_PROJECT_KEY", KEY)
    monkeypatch.setenv("WERA_DEMO_MODE", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def sent(monkeypatch) -> list[dict]:
    """The sender switched on and replaced by a list: what each hook queued, in order."""
    out: list[dict] = []
    monkeypatch.setattr(analytics_events, "enabled", lambda: True)
    monkeypatch.setattr(analytics_events, "_submit", lambda batch: out.extend(batch))
    return out


class TestTheSender:
    def test_the_id_is_the_first_16_hex_of_the_accounts_sha256(self):
        assert analytics_events.account_hash("ana") == hashlib.sha256(b"ana").hexdigest()[:16]
        assert len(analytics_events.account_hash("5b0c6d1e-1f2a-4b3c-8d4e-5f6a7b8c9d0e")) == 16

    @respx.mock
    def test_the_payload(self, posthog):  # noqa: ARG002
        route = respx.post(BATCH).mock(return_value=httpx.Response(200, json={"status": 1}))
        analytics_events.capture(
            "search_finished",
            {
                "channel": "board_search",
                "new_jobs": 7,
                "duration_ms": 1200,
                "partial": False,
                # Free text, an email, a nested value and a bad name: all dropped.
                "title": "Senior Analyst at Acme",
                "email": "ana@example.com",
                "detail": {"a": 1},
                "Bad Name": 1,
            },
            account="ana",
        )
        analytics_events.flush()
        assert route.call_count == 1
        body = route.calls[0].request.read()
        payload = httpx.Response(200, content=body).json()
        assert payload["api_key"] == KEY
        [event] = payload["batch"]
        assert event["event"] == "search_finished"
        assert event["distinct_id"] == analytics_events.account_hash("ana")
        assert event["properties"] == {
            "channel": "board_search",
            "new_jobs": 7,
            "duration_ms": 1200,
            "partial": False,
            "$lib": "wera-agent",
            "environment": "real",
        }
        assert event["timestamp"]
        # Nothing personal anywhere in what was sent.
        assert b"ana@example.com" not in body and b"Acme" not in body and b'"ana"' not in body

    @respx.mock
    def test_a_refusal_or_an_outage_is_never_the_callers_problem(self, posthog):  # noqa: ARG002
        respx.post(BATCH).mock(side_effect=httpx.ConnectError("down"))
        analytics_events.capture("signup", account="ana")
        analytics_events.flush()  # no raise

    @respx.mock
    def test_no_key_sends_nothing(self, monkeypatch):
        monkeypatch.setenv("WERA_DEMO_MODE", "false")
        get_settings.cache_clear()
        route = respx.post(BATCH)
        analytics_events.capture("signup", account="ana")
        analytics_events.flush()
        assert not route.called
        assert analytics_events.enabled() is False

    @respx.mock
    def test_demo_mode_sends_nothing(self, monkeypatch):
        monkeypatch.setenv("POSTHOG_PROJECT_KEY", KEY)
        get_settings.cache_clear()  # WERA_DEMO_MODE=true, as every test starts
        route = respx.post(BATCH)
        analytics_events.capture("signup", account="ana")
        analytics_events.flush()
        assert not route.called

    @respx.mock
    def test_the_local_account_and_unknown_events_send_nothing(self, posthog):  # noqa: ARG002
        route = respx.post(BATCH)
        analytics_events.capture("signup", account=LOCAL)
        analytics_events.capture("signup")  # the context's account: local
        analytics_events.capture("page_text_sent", account="ana")
        analytics_events.flush()
        assert not route.called

    def test_a_session_bound_event_waits_for_the_commit_and_dies_with_a_rollback(self, sent):
        engine = create_engine("sqlite://")
        with Session(engine) as session:
            analytics_events.capture("applied", {"days_to_apply": 2.5}, account="ana", session=session)
            assert sent == []
            session.commit()
        assert [e["event"] for e in sent] == ["applied"]
        with Session(engine) as session:
            session.execute(text("select 1"))  # a transaction under way, as a failing request has
            analytics_events.capture("applied", account="ana", session=session)
            session.rollback()
            session.commit()
        assert len(sent) == 1


def hosted_as(client, account: str):
    return as_account(client, account)


class TestTheHooks:
    def test_a_new_account_is_a_signup_once(self, client, sent):
        send = hosted_as(client, "ana")
        assert send("GET", "/nav").status_code == 200
        assert send("GET", "/nav").status_code == 200
        assert [e["event"] for e in sent] == ["signup"]
        assert sent[0]["distinct_id"] == analytics_events.account_hash("ana")

    def test_profile_saved_and_search_started(self, client, sent):
        give_a_cv_and_profile("ana")
        send = hosted_as(client, "ana")
        profile = send("GET", "/profile").json()
        assert send("PUT", "/profile", profile).status_code == 200
        assert send("POST", "/intake/run", {"channels": ["board_search"]}).status_code == 200
        events = {e["event"]: e["properties"] for e in sent}
        assert events["profile_saved"]["titles"] == len(profile["titles"])
        assert events["search_started"]["channels"] == 1 and events["search_started"]["scheduled"] is False
        # Counts only: no title from the profile went out.
        assert not any(isinstance(v, str) and v in profile["titles"] for e in sent for v in e["properties"].values())

    def test_a_refused_step_is_not_counted(self, client, sent):
        give_a_cv_and_profile("ana")
        send = hosted_as(client, "ana")
        profile = send("GET", "/profile").json()
        refused = send("PUT", "/profile", {**profile, "countries": ["JP"]})
        assert refused.status_code == 422
        assert "profile_saved" not in [e["event"] for e in sent]


class TestFeedback:
    def test_saved_with_the_path_only(self, client):
        send = hosted_as(client, "ana")
        r = send("POST", "/feedback", {"message": "  The jobs list is great  ", "rating": 5, "page": "/jobs?q=secret#x"})
        assert r.status_code == 200, r.text
        assert r.json()["id"] >= 1
        with transaction(LOCAL) as session:
            row = session.query(FeedbackRow).one()
        assert (row.account, row.page, row.rating, row.message) == ("ana", "/jobs", 5, "The jobs list is great")

    @pytest.mark.parametrize(
        "body",
        [
            {"message": ""},
            {"message": "   "},
            {"message": "x" * 2001},
            {"message": "ok", "rating": 6},
            {"message": "ok", "rating": 0},
        ],
    )
    def test_refused_when_out_of_bounds(self, client, body):
        assert hosted_as(client, "ana")("POST", "/feedback", body).status_code == 422

    def test_the_admin_page_lists_it_newest_first(self, client):
        hosted_as(client, "ana")("POST", "/feedback", {"message": "first"})
        hosted_as(client, "ben")("POST", "/feedback", {"message": "second", "page": "/settings"})
        # Self-hosted, the local account is the admin.
        r = client.get("/admin/feedback")
        assert r.status_code == 200, r.text
        items = r.json()["items"]
        assert [i["message"] for i in items] == ["second", "first"]
        assert items[0]["account"] == "ben" and items[0]["page"] == "/settings"

    def test_an_ordinary_account_cant_read_it(self, client):
        r = client.get("/admin/feedback", headers={"Authorization": f"Bearer {TOKEN}", "x-wera-user": "ana"})
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "NOT_ADMIN"

    def test_erase_and_export_cover_it(self):
        assert "feedback" in {table.name for table in erase.ACCOUNT_COLUMN}

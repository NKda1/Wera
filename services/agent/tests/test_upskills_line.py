"""4 Dec (M7): Luna's suggested CV line for a skill the person says they have.

`POST /upskills/summary/line` writes one bullet for one of the CV's roles and saves nothing: the
page shows it editable and saves it, with the skill, only when the person presses Save. The line
goes on the CV under the person's name, so it is held to the CV in code — one sentence, the skill
named, and no number or capitalised name (an employer, a client, a tool) the CV doesn't have.
"""

import pytest
from pydantic import ValidationError

from wera_agent.db.models import FitReportRow
from wera_agent.errors import ApiError
from wera_agent.paths import FIXTURES_DIR
from wera_agent.schemas.cv import MasterCV
from wera_agent.schemas.llm_outputs import UpskillsLineReply, new_figures, new_names
from wera_agent.services import upskills, upskills_summary

from .test_upskills import NOW
from .test_upskills_scope import only_mine, two_jobs  # noqa: F401 — `only_mine` is a fixture

CV = MasterCV.model_validate_json((FIXTURES_DIR / "demo" / "cv.json").read_text())
ROLES = [r.id for r in CV.experience]  # exp-idsu (most recent first), exp-fm
GOOD = "Used Kafka to stream scouting events between the Next.js app and Postgres."


def reply(line: str, role_id: str = "exp-fm", *, term: str = "Kafka", asked: str | None = None) -> UpskillsLineReply:
    return UpskillsLineReply.model_validate(
        {"line": line, "roleId": role_id}, context={"cv": CV, "term": term, "roles": ROLES, "role_id": asked}
    )


class TestTheValidator:
    def test_a_line_held_to_the_cv_passes_as_written(self):
        got = reply(f"- {GOOD}")
        assert (got.line, got.role_id) == (GOOD, "exp-fm")  # the bullet mark comes off

    def test_an_invented_metric_is_asked_again(self):
        with pytest.raises(ValidationError, match="40%"):
            reply("Used Kafka to cut event latency by 40% across the platform.")
        with pytest.raises(ValidationError, match="12"):
            reply("Used Kafka to stream events for 12 basketball clubs.")

    def test_an_employer_the_cv_doesnt_name_is_asked_again(self):
        with pytest.raises(ValidationError, match="Deliveroo"):
            reply("Used Kafka at Deliveroo to stream order events.")

    def test_a_line_without_the_skill_is_asked_again(self):
        with pytest.raises(ValidationError, match="Name the skill"):
            reply("Streamed scouting events between the Next.js app and Postgres.")

    def test_one_sentence_of_thirty_words_at_most(self):
        with pytest.raises(ValidationError, match="one sentence"):
            reply(f"{GOOD} It worked well.")
        with pytest.raises(ValidationError, match="keep it to 30"):
            reply("Used Kafka " + "and streamed events " * 10 + "between services.")

    def test_the_terms_own_digits_and_capitals_and_the_cvs_own_words_are_fine(self):
        assert reply("Applied ISO 27001 controls to the gateway's redaction rules.", term="ISO 27001").line
        assert reply("Kafka streams feed the LangGraph agent's weekly summaries.").line  # opens with the term
        assert new_names("Built it with Presidio and Stripe for Fieldmark.", "Presidio Stripe Fieldmark") == []
        assert new_figures("Cut it by 30% in 2025.", "Saved 30% of review time since 2025.") == []
        assert new_figures("Ran 12 clubs.", "Since 2012.") == ["12"]  # "12" isn't in "2012"

    def test_a_role_the_cv_doesnt_have_becomes_the_most_recent_and_the_asked_role_wins(self):
        assert reply(GOOD, "exp-nowhere").role_id == "exp-idsu"
        assert reply(GOOD, "exp-idsu", asked="exp-fm").role_id == "exp-fm"


class Fake:
    """`structured` for `upskills.line`: answers with `line`, validated like a real reply."""

    def __init__(self, line: str = GOOD, role_id: str = "exp-fm"):
        self.line, self.role_id, self.calls = line, role_id, []

    def __call__(self, session, task, Output, variables, *, context=None, **_):
        assert task == "upskills.line" and Output is UpskillsLineReply
        self.calls.append(variables)
        return Output.model_validate({"line": self.line, "roleId": self.role_id}, context=context)


class TestTheService:
    def test_the_prompt_carries_the_posts_evidence_as_data_and_the_roles(self, only_mine, monkeypatch):  # noqa: F811
        fake = Fake()
        monkeypatch.setattr(upskills_summary, "structured", fake)
        two_jobs(only_mine)
        report = upskills.report(only_mine.s, only_mine.cv(), now=NOW)
        got = upskills_summary.suggest_line(only_mine.s, only_mine.cv(), report, "  Kafka ")
        sent = fake.calls[0]
        assert sent["skill"].startswith("<<<UNTRUSTED DATA") and "Skill: Kafka" in sent["skill"]
        assert "Jobs asking for it: 2" in sent["skill"] and "Graduate Engineer" in sent["skill"]
        assert "Upco" not in sent["skill"]  # employers stay out
        assert "[role id: exp-fm] Founder and Developer at Fieldmark" in sent["roles"]
        assert "Stripe" in sent["roles"] and sent["role"] == "Pick the role where the skill fits best."
        assert (got.term, got.line, got.role_id) == ("Kafka", GOOD, "exp-fm")

    def test_a_cv_with_no_role_is_refused_before_any_call(self, only_mine, monkeypatch):  # noqa: F811
        fake = Fake()
        monkeypatch.setattr(upskills_summary, "structured", fake)
        cv = only_mine.cv().model_copy(update={"experience": []})
        with pytest.raises(ApiError) as err:
            upskills_summary.suggest_line(only_mine.s, cv, upskills.report(only_mine.s, cv, now=NOW), "Kafka")
        assert (err.value.status, err.value.code) == (422, "VALIDATION") and "Experience" in err.value.message
        assert fake.calls == []

    def test_an_unknown_role_is_refused_and_a_known_one_is_asked_for(self, only_mine, monkeypatch):  # noqa: F811
        fake = Fake(role_id="exp-idsu")
        monkeypatch.setattr(upskills_summary, "structured", fake)
        cv = only_mine.cv()
        report = upskills.report(only_mine.s, cv, now=NOW)
        with pytest.raises(ApiError, match="isn't on your CV"):
            upskills_summary.suggest_line(only_mine.s, cv, report, "Kafka", "exp-gone")
        got = upskills_summary.suggest_line(only_mine.s, cv, report, "Kafka", "exp-fm")
        assert got.role_id == "exp-fm" and fake.calls[0]["role"] == "Write the line for the role exp-fm."

    def test_a_term_the_report_doesnt_have_still_gets_a_line(self, only_mine, monkeypatch):  # noqa: F811
        fake = Fake()
        monkeypatch.setattr(upskills_summary, "structured", fake)
        report = upskills.report(only_mine.s, only_mine.cv(), now=NOW)
        upskills_summary.suggest_line(only_mine.s, only_mine.cv(), report, "Kafka")
        assert "No job in the report names it yet." in fake.calls[0]["skill"]


class TestTheRoute:
    def test_demo_mode_suggests_a_line_and_saves_nothing(self, api, store):
        store.s.query(FitReportRow).delete()
        two_jobs(store)
        store.s.commit()
        before = api.ok("GET", "/cv")
        got = api.ok("POST", "/upskills/summary/line", {"term": "Kafka"})
        assert got["term"] == "Kafka" and "Kafka" in got["line"]
        assert got["roleId"] == "exp-idsu" and got["model"].startswith("demo:")
        assert api.ok("POST", "/upskills/summary/line", {"term": "Kafka", "roleId": "exp-fm"})["roleId"] == "exp-fm"
        assert api.ok("GET", "/cv") == before  # no skill, no bullet, no new version

    def test_a_cv_with_no_role_is_a_422(self, api, store):
        cv = store.cv().model_copy(update={"experience": []})
        store.put_cv(cv, rescore=False, replace=True)
        store.s.commit()
        status, body = api("POST", "/upskills/summary/line", {"term": "Kafka"})
        assert status == 422 and body["error"]["code"] == "VALIDATION"
        assert body["error"]["message"].startswith("Add a role under Experience first")

    def test_the_term_is_required_and_bounded(self, api):
        assert api.code("POST", "/upskills/summary/line", {"term": ""}) == "VALIDATION"
        assert api.code("POST", "/upskills/summary/line", {"term": "x" * 81}) == "VALIDATION"
        assert api.code("POST", "/upskills/summary/line", {"term": "Kafka", "roleId": "exp-gone"}) == "VALIDATION"

    def test_the_budget_error_comes_back_as_usual(self, api, monkeypatch):
        def spent(*_a, **_k):
            raise ApiError(402, "BUDGET_EXCEEDED", "This week's model budget is spent.")

        monkeypatch.setattr(upskills_summary, "structured", spent)
        assert api.code("POST", "/upskills/summary/line", {"term": "Kafka"}) == "BUDGET_EXCEEDED"

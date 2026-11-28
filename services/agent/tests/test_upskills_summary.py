"""UPSK-08 (23 Nov): the front of the Upskills page — the analyst's written summary, the next moves,
and quick wins the person can add to their skills.

The summary is written once per CV version and report fingerprint: in the analyst's own call when
it has terms to send, else in a small call of its own at most once a day while the report has moved.
Every sentence is held to the report in code — one naming a skill the report doesn't, or a number
its overview doesn't give, is dropped. The next moves are the top gaps, grouped by kind, in code.
"""

import pytest

from wera_agent.db.session import transaction
from wera_agent.schemas.llm_outputs import UpskillsNotes
from wera_agent.schemas.upskills import Upskill, UpskillJob
from wera_agent.services import upskills, upskills_analyst
from wera_agent.services.store import Store

from .test_upskills import DAY, NOW
from .test_upskills_analyst import Fake, analyse, analyst_on, fake, jobs, note  # noqa: F401 — fixtures

KAFKA = "Kafka is the gap most of these jobs share: a project using it is the quickest way to show it."


class Writes(Fake):
    """The fake model, with a summary when it was sent an overview."""

    def __init__(self, summary: str):
        super().__init__()
        self.summary = summary

    def __call__(self, session, task, Output, variables, *, context=None, **_):
        terms = [t["term"] for t in context["upskills"]]
        self.calls.append({"terms": terms, "prompt": variables["terms"]})
        reply = {"notes": self.answer(terms), "summary": self.summary if "Report overview" in variables["terms"] else None}
        return UpskillsNotes.model_validate(reply, context=context)


@pytest.fixture
def writes(fake, monkeypatch):  # noqa: F811 — `fake` is the imported fixture
    def make(summary: str = KAFKA) -> Writes:
        model = Writes(summary)
        monkeypatch.setattr(upskills_analyst, "structured", model)
        return model

    return make


def kept() -> str | None:
    with transaction() as session:
        return upskills_analyst.summary_for(session, Store(session).cv().version)


@pytest.mark.usefixtures("client")
class TestTheSummary:
    def test_written_with_the_terms_and_kept_for_the_cv_version(self, writes):
        model = writes()
        jobs((1, 3, "Kafka"), (2, 3, "Kafka"))
        got = analyse()
        assert len(model.calls) == 1 and model.calls[0]["terms"] == ["Kafka"] and "Report overview" in model.calls[0]["prompt"]
        assert got.summary == KAFKA == kept()

    def test_not_written_again_until_the_report_moves_and_then_once_a_day_alone(self, writes):
        model = writes()
        jobs((1, 3, "Kafka"))
        analyse()
        analyse()
        assert len(model.calls) == 1  # nothing moved: no call
        note("snowflake")
        jobs((2, 3, "Snowflake"))  # the report moved, with nothing new to label
        analyse()
        assert len(model.calls) == 1  # written within the day: it waits
        with transaction() as session:
            cv = Store(session).cv()
        got = upskills_analyst.analyse(cv, now=NOW + DAY)
        assert len(model.calls) == 2 and model.calls[1]["terms"] == [] and got.summary == KAFKA

    def test_a_sentence_naming_a_skill_outside_the_report_is_dropped(self, writes):
        writes(f"{KAFKA} Rust would help too.")  # Rust: a skill the citation guard knows, not in this report
        jobs((1, 3, "Kafka"))
        assert analyse().summary == KAFKA

    def test_a_number_the_overview_doesnt_give_is_dropped(self, writes):
        writes(f"{KAFKA} 37 of them mark it required.")
        jobs((1, 3, "Kafka"))
        assert analyse().summary == KAFKA

    def test_a_longer_term_the_report_names_isnt_read_as_a_shorter_one(self):
        held = upskills_analyst.held_to_report(
            "Financial modelling comes first.", allowed=["Financial modelling"], vocabulary=["modelling", "SQL"], numbers=""
        )
        assert held == "Financial modelling comes first."

    def test_nothing_left_keeps_nothing(self, writes):
        writes("Learn Rust and Docker.")
        jobs((1, 3, "Kafka"))
        assert analyse().summary is None and kept() is None

    def test_a_failure_waits_a_day_before_asking_alone(self, writes, monkeypatch):
        from wera_agent.errors import ApiError

        jobs((1, 3, "Kafka"))
        note("kafka")

        def refused(*_a, **_k):
            raise ApiError(502, "LLM_BAD_OUTPUT", "no")

        monkeypatch.setattr(upskills_analyst, "structured", refused)
        assert analyse().error == "LLM_BAD_OUTPUT"
        model = writes()
        analyse()
        assert model.calls == []

    def test_the_page_reads_it_with_what_adding_a_skill_sets_off(self, writes, api):
        writes()
        jobs((1, 3, "Kafka"))
        analyse()
        got = api.ok("GET", "/upskills")
        assert got["summary"] == KAFKA
        assert got["rescoreJobs"] >= 0 and "scoreAllowance" in got
        assert all(w["inSkills"] is False for w in got["quickWins"])

    def test_the_demo_writes_one_through_the_gateway(self):
        jobs((1, 3, "Kafka"), (2, 3, "Kafka"))
        got = analyse()
        assert got.summary and "Kafka" in got.summary


def gap(term: str, score: float, category: str | None, company: str = "Acme") -> Upskill:
    return Upskill(
        term=term,
        category=category,
        jobs=int(score),
        share=0.1,
        required_share=1.0,
        score=score,
        trend="steady",
        recent=0,
        previous=0,
        close_to=[],
        examples=[UpskillJob(id=f"job-{term}", title="Analyst", company=company)],
        evidence=f"A project using {term}",
    )


class TestNextMoves:
    def test_the_top_five_grouped_by_kind_in_the_order_of_their_best(self):
        missing = [
            gap("SQL", 9, "hard_skill"),
            gap("CFA", 8, "qualification"),
            gap("Bloomberg", 7, "tool"),
            gap("Valuation", 6, "methodology"),
            gap("ACCA", 5, "qualification"),
            gap("Python", 1, "hard_skill"),  # sixth: left out
        ]
        moves = upskills.next_moves(missing)
        assert [(m.term, m.kind) for m in moves] == [
            ("SQL", "skill"),
            ("Valuation", "skill"),
            ("CFA", "qualification"),
            ("ACCA", "qualification"),
            ("Bloomberg", "tool"),
        ]
        assert moves[0].evidence == "A project using SQL" and moves[0].asked_by == ["Acme"]

    def test_ordered_by_the_codes_weights_not_the_lists_order(self):
        moves = upskills.next_moves([gap("Docker", 2, "tool"), gap("Kafka", 9, "tool"), gap("CFA", 4, None)])
        assert [m.term for m in moves] == ["Kafka", "Docker", "CFA"] and moves[2].kind == "skill"

    def test_on_the_report_from_its_own_gap_list(self, store):
        from .test_upskills import job, scored

        scored(store, job(1), ("Kafka", "required"))
        report = upskills.report(store.s, store.cv(), now=NOW)
        assert {m.term for m in report.next_moves} == {u.term for u in report.missing[: upskills.NEXT_MOVES]}
        assert "Kafka" in {u.term for u in report.missing}

"""4 Dec (M9): CV strength — the master CV reviewed against every job its searches scored.

Arithmetic over the stored fit reports, with the Jobs screen's own totals: the mean, the share of
strong matches, the four parts with the weakest marked, each search title's jobs, the trend against
the previous CV version, and the top gaps from Upskills. Luna's review is kept per strength version
and held to the numbers it was sent.
"""

import pytest
from pydantic import ValidationError
from sqlalchemy import event

from wera_agent.db.session import engine
from wera_agent.domain.scoring import fit_total
from wera_agent.nodes import fit
from wera_agent.schemas.jobs import FitEvidence, Job, JobKeyword, SubScore
from wera_agent.schemas.llm_outputs import CvReviewReply
from wera_agent.schemas.upskills import QuickWin, Upskill, UpskillsReport
from wera_agent.services import cv_strength, upskills
from wera_agent.services.store import save_job

from .test_upskills import NOW, job
from .test_upskills_scope import only_mine  # noqa: F401 — a fixture


def sub(score: float) -> SubScore:
    return SubScore(score=score, job_quote="", cv_bullet_ids=[])


def scored(
    store,
    i: int,
    parts: tuple[float, float, float, float],
    *,
    title: str | None = None,
    terms: tuple[str, ...] = ("Kafka",),
    cv_version: int | None = None,
    status: str = "full",
) -> Job:
    """A scored job: `parts` are core, adjacent, experience and eligibility. Undated, so its
    freshness is the stale 1."""
    j = job(i)
    j = j.model_copy(update={"title": title or j.title, "description_status": status})
    save_job(store.s, j, questions=[])
    core, adjacent, experience, eligibility = (sub(p) for p in parts)
    evidence = FitEvidence(
        core=core, adjacent=adjacent, experience=experience, eligibility=eligibility, reason="", job_quote="",
        cv_bullet_ids=[], model="demo", keywords=[JobKeyword(term=t, weight="required", category="tool") for t in terms],
    )  # fmt: skip
    version = store.cv().version if cv_version is None else cv_version
    fit.save_evidence(store.s, j, evidence, cv_version=version, now=NOW)
    return j


def total(store, parts: tuple[float, float, float, float], rough: bool = False) -> float:
    core, adjacent, experience, eligibility = (sub(p) for p in parts)
    e = FitEvidence(
        core=core, adjacent=adjacent, experience=experience, eligibility=eligibility, reason="", job_quote="",
        cv_bullet_ids=[], model="demo", keywords=[],
    )  # fmt: skip
    return fit_total(e, 1.0, upskills._weights(store.s), rough)


def strength(store):
    return cv_strength.build(store.s, store.cv(), store.get_profile(), NOW)


STRONG = (10.0, 10.0, 8.0, 10.0)
WEAK = (4.0, 4.0, 2.0, 6.0)


class TestTheNumbers:
    def test_nothing_scored_is_nothing_to_review(self, only_mine):  # noqa: F811
        got = strength(only_mine)
        assert (got.jobs, got.score, got.strong_share, got.parts, got.searches) == (0, None, None, [], [])
        assert got.strong_at == cv_strength.STRONG_AT == 6.5

    def test_the_mean_is_the_jobs_screens_totals_and_the_parts_their_sub_scores(self, only_mine):  # noqa: F811
        scored(only_mine, 1, STRONG)
        scored(only_mine, 2, WEAK)
        got = strength(only_mine)
        assert got.jobs == 2
        assert got.score == round((total(only_mine, STRONG) + total(only_mine, WEAK)) / 2, 1)
        assert total(only_mine, (10, 10, 10, 10)) == 9.1  # every part 10, undated: the stale freshness of 1
        by_part = {p.part: p for p in got.parts}
        assert [p.label for p in got.parts] == ["Core skills", "Adjacent skills", "Experience", "Eligibility"]
        assert (by_part["core"].score, by_part["experience"].score, by_part["eligibility"].score) == (7.0, 5.0, 8.0)
        assert [p.part for p in got.parts if p.weakest] == ["experience"]

    def test_the_strong_share_counts_the_good_band_and_never_a_rough_score(self, only_mine):  # noqa: F811
        scored(only_mine, 1, STRONG)
        scored(only_mine, 2, WEAK)
        scored(only_mine, 3, (10, 10, 10, 10), status="partial")  # capped at 6.5, but only rough
        got = strength(only_mine)
        assert total(only_mine, (10, 10, 10, 10), rough=True) == 6.5
        assert got.strong_share == round(1 / 3, 3)

    def test_jobs_join_the_profile_title_theirs_is_most_like(self, only_mine):  # noqa: F811
        titles = only_mine.get_profile().titles  # AI Engineer, Graduate Software Engineer, ML Engineer, Backend Engineer (Python)
        assert "AI Engineer" in titles and "Graduate Software Engineer" in titles
        scored(only_mine, 1, STRONG, title="Senior AI Engineer, Platform")
        scored(only_mine, 2, WEAK, title="AI Engineer")
        scored(only_mine, 3, WEAK, title="Graduate Engineer")
        scored(only_mine, 4, STRONG, title="Investment Banking Analyst")  # like no search title
        got = strength(only_mine)
        assert got.jobs == 4
        assert [(s.title, s.jobs) for s in got.searches] == [("AI Engineer", 2), ("Graduate Software Engineer", 1)]
        ai = got.searches[0]
        assert ai.score == round((total(only_mine, STRONG) + total(only_mine, WEAK)) / 2, 1) and ai.strong_share == 0.5
        assert (ai.best_job_id, ai.best_job_title, ai.best_score) == (
            "job-up-1",
            "Senior AI Engineer, Platform",
            total(only_mine, STRONG),
        )
        assert cv_strength.search_of("Frontend Designer", titles) is None

    def test_the_trend_reads_the_jobs_still_scored_for_the_previous_cv(self, only_mine):  # noqa: F811
        now_version = only_mine.cv().version
        scored(only_mine, 1, STRONG)
        for i in (2, 3):
            scored(only_mine, i, WEAK, cv_version=now_version - 1)
        assert strength(only_mine).previous_score is None  # two jobs: too few to compare
        scored(only_mine, 4, WEAK, cv_version=now_version - 1)
        got = strength(only_mine)
        assert (got.previous_score, got.previous_cv_version) == (total(only_mine, WEAK), now_version - 1)

    def test_the_gaps_are_upskills_own(self, only_mine):  # noqa: F811
        scored(only_mine, 1, WEAK, terms=("Kafka", "Terraform"))
        scored(only_mine, 2, WEAK, terms=("Kafka",))
        got = strength(only_mine)
        kafka = next(g for g in got.gaps if g.term == "Kafka")
        assert (kafka.jobs, kafka.status) == (2, "missing") and len(got.gaps) <= cv_strength.GAPS

    def test_quick_wins_come_first_then_gaps_by_weight(self):
        def win(t: str) -> QuickWin:
            return QuickWin(term=t, jobs=3, share=0.1, line="x")

        def gap(t: str) -> Upskill:
            return Upskill(
                term=t,
                jobs=2,
                share=0.1,
                required_share=1,
                score=2,
                trend="steady",
                recent=0,
                previous=0,
                close_to=[],
                examples=[],
            )

        report = UpskillsReport(
            window_days=60, jobs_considered=5, quick_wins=[win(t) for t in "ABCDE"], missing=[gap(t) for t in "XYZ"]
        )
        got = cv_strength.gaps_of(report)
        assert [(g.term, g.status) for g in got] == [
            ("A", "quick_win"), ("B", "quick_win"), ("C", "quick_win"), ("X", "missing"), ("Y", "missing"), ("Z", "missing")
        ]  # fmt: skip

    def test_the_version_moves_with_the_scores(self, only_mine):  # noqa: F811
        scored(only_mine, 1, STRONG)
        first = strength(only_mine).version
        assert strength(only_mine).version == first
        scored(only_mine, 2, WEAK)
        assert strength(only_mine).version != first

    def test_it_reads_in_a_fixed_number_of_queries(self, only_mine):  # noqa: F811
        def statements() -> int:
            seen: list[str] = []
            listen = lambda *args: seen.append(args[2])  # noqa: E731 — (conn, cursor, statement, …)
            event.listen(engine(), "before_cursor_execute", listen)
            try:
                strength(only_mine)
            finally:
                event.remove(engine(), "before_cursor_execute", listen)
            return len(seen)

        for i in (1, 2):
            scored(only_mine, i, STRONG, title="AI Engineer")
        strength(only_mine)  # warmed: the first read loads what the session then holds
        few = statements()
        for i in range(3, 13):
            scored(only_mine, i, WEAK, title="AI Engineer", terms=("Kafka", f"Tool{i}"))
        strength(only_mine)
        assert statements() == few


INPUT = (
    "Average fit: 6.4 out of 10.\nParts of the fit, out of 10:\n- Experience: 5.1 (weakest)\n"
    "- Kafka: asked by 40 jobs; not on the CV"
)
CONTEXT = {"input": INPUT, "allowed": ["Kafka", "Experience"], "vocabulary": ["Kafka", "Docker", "modelling"]}


class TestTheReviewValidator:
    def test_held_to_the_numbers_passes(self):
        text = "Your CV averages 6.4 out of 10. Experience is the weakest part at 5.1. Start with Kafka."
        assert CvReviewReply.model_validate({"text": text}, context=CONTEXT).text == text

    def test_an_invented_number_is_asked_again(self):
        with pytest.raises(ValidationError, match="72%"):
            CvReviewReply.model_validate({"text": "Your CV averages 6.4, and 72% of jobs want Kafka."}, context=CONTEXT)

    def test_a_skill_it_wasnt_given_is_asked_again(self):
        with pytest.raises(ValidationError, match="Docker"):
            CvReviewReply.model_validate({"text": "Add Kafka and Docker to your skills."}, context=CONTEXT)

    def test_plain_words_the_posts_listed_are_not_skills_named(self):
        # 5 Dec, live: the posts' keywords held "Make", "Skills" and "Tools", and both attempts at
        # an ordinary review were refused for them. A plain word names a skill only when it is
        # capitalised mid-sentence, as a product is.
        context = {**CONTEXT, "vocabulary": ["Kafka", "Make", "Skills", "Tools", "security", "Snowflake"]}
        text = "Make sure Experience reads clearly. Then put Kafka in your skills list, with security in mind."
        assert CvReviewReply.model_validate({"text": text}, context=context).text == text
        with pytest.raises(ValidationError, match="Snowflake"):
            CvReviewReply.model_validate({"text": "Start with Kafka, then add Snowflake."}, context=context)

    def test_a_word_the_input_uses_is_allowed(self):
        context = {**CONTEXT, "input": INPUT + "\n- skills list", "vocabulary": ["Kafka", "Skills"]}
        text = "Your CV averages 6.4 out of 10. Skills list first: add Kafka."
        assert CvReviewReply.model_validate({"text": text}, context=context).text == text

    def test_cut_to_three_whole_sentences(self):
        got = CvReviewReply.model_validate({"text": "One. Two. Three. Four."}, context=CONTEXT)
        assert got.text == "One. Two. Three."


class Counts:
    """`structured` for `cv.review`, counting calls; validated like a real reply."""

    def __init__(self, text: str):
        self.text, self.calls = text, []

    def __call__(self, session, task, Output, variables, *, context=None, **_):
        assert task == "cv.review" and Output is CvReviewReply
        self.calls.append(variables)
        return Output.model_validate({"text": self.text}, context=context)


class TestTheReview:
    def test_kept_per_version_and_stale_after_a_cv_change(self, only_mine, monkeypatch):  # noqa: F811
        scored(only_mine, 1, STRONG, title="AI Engineer")
        scored(only_mine, 2, WEAK, title="AI Engineer")
        got = strength(only_mine)
        model = Counts(f"Your CV averages {got.score:.1f} out of 10 across these jobs.")
        monkeypatch.setattr(cv_strength, "structured", model)

        review = cv_strength.write_review(only_mine.s, got, NOW, cv=only_mine.cv())
        assert review.text == model.text and review.version == got.version and len(model.calls) == 1
        assert "<<<UNTRUSTED DATA" in model.calls[0]["strength"] and "Kafka" in model.calls[0]["strength"]
        assert cv_strength.write_review(only_mine.s, got, NOW, cv=only_mine.cv()) == review
        assert len(model.calls) == 1  # kept: no second call
        assert cv_strength.review_state(only_mine.s, got.version) == (review, False)

        cv = only_mine.cv()
        only_mine.put_cv(cv.model_copy(update={"summary": None}))
        moved = strength(only_mine)
        assert moved.version != got.version
        assert cv_strength.review_state(only_mine.s, moved.version) == (review, True)
        cv_strength.write_review(only_mine.s, moved, NOW, force=True)
        assert len(model.calls) == 2

    def test_nothing_scored_says_so_without_a_call(self, only_mine, monkeypatch):  # noqa: F811
        model = Counts("unused")
        monkeypatch.setattr(cv_strength, "structured", model)
        got = cv_strength.write_review(only_mine.s, strength(only_mine), NOW)
        assert got.model == "none" and "Run a search" in got.text and model.calls == []


def test_the_routes_answer_in_demo_mode(api):
    before = api.ok("GET", "/cv/strength")
    assert before["jobs"] > 0 and before["score"] is not None and before.get("review") is None
    assert {p["part"] for p in before["parts"]} == {"core", "adjacent", "experience", "eligibility"}
    review = api.ok("POST", "/cv/strength/review")
    assert review["text"].startswith("Your CV averages") and review["version"] == before["version"]
    after = api.ok("GET", "/cv/strength")
    assert after["review"] == review and after["reviewStale"] is False
    assert api.ok("POST", "/cv/strength/review?force=true")["createdAt"] >= review["createdAt"]

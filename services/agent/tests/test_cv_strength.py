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
from wera_agent.llm import demo
from wera_agent.nodes import fit
from wera_agent.schemas.cv_strength import CvReview, ReviewFix
from wera_agent.schemas.jobs import EducationAsk, FitEvidence, Job, JobKeyword, SubScore
from wera_agent.schemas.llm_outputs import MAX_FIXES, CvReviewReply
from wera_agent.schemas.upskills import QuickWin, Upskill, UpskillsReport
from wera_agent.services import cv_strength, upskills
from wera_agent.services.store import save_job, set_kv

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
    post: str | None = None,
    seniority: str | None = None,
    education: EducationAsk | None = None,
) -> Job:
    """A scored job: `parts` are core, adjacent, experience and eligibility. Undated, so its
    freshness is the stale 1. 6 Dec (M25): `post`, `seniority` and `education` for the reasons."""
    j = job(i)
    update = {"title": title or j.title, "description_status": status, "seniority": seniority}
    j = j.model_copy(update=update | ({"description_md": post} if post else {}))
    save_job(store.s, j, questions=[])
    core, adjacent, experience, eligibility = (sub(p) for p in parts)
    evidence = FitEvidence(
        core=core, adjacent=adjacent, experience=experience, eligibility=eligibility, reason="", job_quote="",
        cv_bullet_ids=[], model="demo", keywords=[JobKeyword(term=t, weight="required", category="tool") for t in terms],
        education=education,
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


def post(*lines: str) -> str:
    """A job ad with these lines among filler, laid out by `description` for its facts."""
    return "\n\n".join(["About the role", "You will build data pipelines for our analysts.", *lines, "We value curiosity. " * 12])


THREE_YEARS = "You will need 3+ years of experience in data engineering."
NO_VISA = "We are unable to offer visa sponsorship for this role."
SC = "You must be able to obtain SC clearance before starting."
MASTER = EducationAsk(level="master", subjects=["Computer Science"], required=True)


class TestTheReasons:
    """6 Dec (M25): what holds the CV back, counted in code over the jobs strength counts. The demo
    CV has about 2.3 years of dated work (Sept 2024 to now, the internship inside it) and a BSc; the
    profile's levels are graduate, junior and entry."""

    def test_years_asked_reads_the_least_a_post_asks(self):
        assert cv_strength.years_asked("At least 3 years of experience") == 3
        assert cv_strength.years_asked("2 to 6 years of post-graduation professional experience") == 2
        assert cv_strength.years_asked("7+ years of finance experience") == 7
        assert cv_strength.years_asked("0-2 years of experience") is None
        assert cv_strength.years_asked("") is None

    def test_cv_years_counts_overlapping_roles_once_and_present_as_now(self, only_mine):  # noqa: F811
        cv = only_mine.cv()
        assert cv_strength.cv_years(cv, NOW) == 2.3  # 2024-09 to 2026-12; the internship overlaps
        role = cv.experience[0]
        dated = cv.model_copy(update={"experience": [
            role.model_copy(update={"start": "2018-01", "end": "2019-12"}),  # 2 years
            role.model_copy(update={"start": "2019-07", "end": "2020-06"}),  # half of it overlaps
            role.model_copy(update={"start": "", "end": "present"}),  # unreadable: left out
        ]})  # fmt: skip
        assert cv_strength.cv_years(dated, NOW) == 2.5

    def test_each_reason_counted_over_the_jobs(self, only_mine):  # noqa: F811
        for i in range(1, 5):
            scored(only_mine, i, WEAK, post=post(THREE_YEARS, NO_VISA if i <= 2 else "Visa sponsorship is available for this role."),
                   education=MASTER if i == 4 else None)  # fmt: skip
        scored(only_mine, 5, WEAK, post=post("You will need 5+ years of experience in data engineering."), education=MASTER)
        scored(only_mine, 6, WEAK, post=post("You will need 2 years of experience in data engineering."), seniority="graduate")
        for i in (7, 8):
            scored(only_mine, i, WEAK, post=post(SC))
        scored(only_mine, 9, WEAK, seniority="senior")
        scored(only_mine, 10, WEAK, seniority="lead", status="partial")
        got = strength(only_mine)
        assert got.jobs == 10
        assert [(r.kind, r.label, r.jobs) for r in got.reasons] == [
            ("years", "3+ years of experience", 5),  # 2 years (job 6) is under the CV's 2.3
            ("right_to_work", "The right to work, with no visa sponsorship", 2),  # "available" isn't a limit
            ("vetting", "Security vetting or clearance", 2),
            ("seniority", "A level above graduate", 2),
            ("degree", "A master's degree or higher", 2),
            ("rough", "Scored from a summary, not the full ad", 1),
        ]

    def test_years_only_above_what_the_cv_shows(self, only_mine):  # noqa: F811
        scored(only_mine, 1, WEAK, post=post(THREE_YEARS))
        scored(only_mine, 2, WEAK, post=post("You will need 5+ years of experience in data engineering."))
        cv = only_mine.cv()
        four = cv.model_copy(update={"experience": [cv.experience[0].model_copy(update={"start": "2023-01", "end": "present"})]})
        got = cv_strength.build(only_mine.s, four, only_mine.get_profile(), NOW)
        assert [(r.kind, r.label, r.jobs) for r in got.reasons] == [("years", "5+ years of experience", 1)]

    def test_a_reason_under_a_tenth_of_the_jobs_is_left_out(self, only_mine):  # noqa: F811
        scored(only_mine, 1, WEAK, post=post(NO_VISA))
        for i in range(2, 12):
            scored(only_mine, i, WEAK)
        assert strength(only_mine).reasons == []  # 1 of 11
        scored(only_mine, 12, WEAK, post=post(NO_VISA))
        assert [(r.kind, r.jobs) for r in strength(only_mine).reasons] == [("right_to_work", 2)]  # 2 of 12

    def test_the_review_input_carries_the_reasons_the_cv_and_the_areas(self, only_mine):  # noqa: F811
        for i in (1, 2):
            scored(only_mine, i, WEAK, title="AI Engineer", post=post(THREE_YEARS))
        got = strength(only_mine)
        text = cv_strength.review_input(got, only_mine.cv(), NOW)
        assert "Reasons WERA counted, of the 2 jobs" in text and "- 3+ years of experience: 2 of 2 jobs" in text
        assert "- About 2.3 years of dated work experience." in text and "- Highest degree: a bachelor's." in text
        assert "  - Founder and Developer, Fieldmark, 2024-09 to present" in text
        assert "Areas a fix may name: Core skills; Adjacent skills; Experience; Eligibility; Search: AI Engineer; Skills." in text
        best, gaps = text.split("<<<UNTRUSTED DATA")[1:]
        assert "- AI Engineer: AI Engineer, fit" in best
        assert "- Kafka: asked by 2 of the 2 jobs (100%), required by 100% of those asking; not on the CV" in gaps


INPUT = (
    "Average fit: 6.4 out of 10.\nParts of the fit, out of 10:\n- Experience: 5.1 (weakest)\n"
    "- 3+ years of experience: 41 of 179 jobs\n- Kafka: asked by 40 of the 179 jobs; not on the CV"
)
CONTEXT = {
    "input": INPUT,
    "allowed": ["Kafka", "Experience", "3+ years of experience", "Skills"],
    "vocabulary": ["Kafka", "Docker", "modelling"],
    "areas": ["Core skills", "Experience", "Search: AI Engineer", "Skills"],
    "terms": ["Kafka"],
}
DIAGNOSIS = "Your CV averages 6.4 out of 10, held back most by Experience at 5.1."
YEARS_FIX = {
    "area": "Experience",
    "reason": "41 of 179 jobs ask for 3+ years of experience.",
    "action": "Put the dates and scope of your two most recent roles first so the experience reads as continuous.",
}
KAFKA_FIX = {
    "area": "skills",
    "reason": "Kafka is asked by 40 jobs.",
    "action": "Add Kafka to your skills list and name it in the role where you used it.",
    "term": "kafka",
}


def review(diagnosis: str = DIAGNOSIS, fixes: list[dict] | None = None, context: dict = CONTEXT) -> CvReviewReply:
    return CvReviewReply.model_validate(
        {"diagnosis": diagnosis, "fixes": [YEARS_FIX, KAFKA_FIX] if fixes is None else fixes}, context=context
    )


class TestTheReviewValidator:
    def test_held_to_the_numbers_passes_with_the_area_and_term_as_given(self):
        got = review()
        assert got.diagnosis == DIAGNOSIS
        assert [(f.area, f.term) for f in got.fixes] == [("Experience", None), ("Skills", "Kafka")]

    def test_an_invented_number_is_asked_again_wherever_it_is(self):
        with pytest.raises(ValidationError, match="72%"):
            review(fixes=[{**YEARS_FIX, "reason": "72% of jobs ask for 3+ years of experience."}])
        with pytest.raises(ValidationError, match="8.2"):
            review(diagnosis="Your CV averages 8.2 out of 10.")

    def test_a_skill_it_wasnt_given_is_asked_again(self):
        with pytest.raises(ValidationError, match="Docker"):
            review(fixes=[{**KAFKA_FIX, "action": "Add Kafka and Docker to your skills."}])

    def test_plain_words_the_posts_listed_are_not_skills_named(self):
        # 5 Dec, live: the posts' keywords held "Make", "Skills" and "Tools", and both attempts at
        # an ordinary review were refused for them. A plain word names a skill only when it is
        # capitalised mid-sentence, as a product is.
        context = {**CONTEXT, "vocabulary": ["Kafka", "Make", "Skills", "Tools", "security", "Snowflake"]}
        fix = {**KAFKA_FIX, "action": "Make sure Kafka is in your skills list, with security in mind."}
        assert review(fixes=[fix], context=context).fixes[0].action == fix["action"]
        with pytest.raises(ValidationError, match="Snowflake"):
            review(fixes=[{**KAFKA_FIX, "action": "Start with Kafka, then add Snowflake."}], context=context)

    def test_more_than_three_fixes_are_cut_to_three(self):
        fixes = [YEARS_FIX, KAFKA_FIX,
                 {"area": "Search: AI Engineer", "reason": "Kafka is asked by 40 jobs.", "action": "Name the AI Engineer title in your headline."},
                 {"area": "Core skills", "reason": "Experience is 5.1.", "action": "Open each role with its outcome."}]  # fmt: skip
        assert MAX_FIXES == 3 and len(review(fixes=fixes).fixes) == 3

    def test_an_area_not_listed_is_asked_again(self):
        with pytest.raises(ValidationError, match="isn't an area"):
            review(fixes=[{**YEARS_FIX, "area": "Your summary"}])

    def test_the_same_fix_twice_is_asked_again(self):
        with pytest.raises(ValidationError, match="Give each fix once"):
            review(fixes=[YEARS_FIX, {**YEARS_FIX, "area": "Core skills"}])
        with pytest.raises(ValidationError, match="Give each fix once"):
            review(fixes=[KAFKA_FIX, {**KAFKA_FIX, "action": "Put Kafka first in your skills list."}])

    def test_a_term_that_isnt_a_gap_is_dropped(self):
        assert review(fixes=[{**YEARS_FIX, "term": "Rust"}]).fixes[0].term is None

    def test_one_sentence_diagnosis_and_at_least_one_fix(self):
        assert review(diagnosis=DIAGNOSIS + " And more besides.").diagnosis == DIAGNOSIS
        with pytest.raises(ValidationError, match="one whole sentence"):
            review(diagnosis="Your CV " + "really " * 40 + "falls short.")
        with pytest.raises(ValidationError, match="one to 3 fixes"):
            review(fixes=[])
        with pytest.raises(ValidationError, match="220 characters"):
            review(fixes=[{**YEARS_FIX, "action": "Put " + "the dates " * 40 + "first."}])


ASKED_BY_BOTH = "Kafka is asked by 2 of the 2 jobs."


class Counts:
    """`structured` for `cv.review`, counting calls; validated like a real reply."""

    def __init__(self, diagnosis: str, fixes: list[dict] | None = None):
        self.reply, self.calls = {"diagnosis": diagnosis, "fixes": fixes or [{**KAFKA_FIX, "reason": ASKED_BY_BOTH}]}, []

    def __call__(self, session, task, Output, variables, *, context=None, **_):
        assert task == "cv.review" and Output is CvReviewReply
        self.calls.append((variables, context))
        return Output.model_validate(self.reply, context=context)


class TestTheReview:
    def test_kept_per_version_and_stale_after_a_cv_change(self, only_mine, monkeypatch):  # noqa: F811
        scored(only_mine, 1, STRONG, title="AI Engineer")
        scored(only_mine, 2, WEAK, title="AI Engineer")
        got = strength(only_mine)
        model = Counts(f"Your CV averages {got.score:.1f} out of 10 across these jobs.")
        monkeypatch.setattr(cv_strength, "structured", model)

        review = cv_strength.write_review(only_mine.s, got, NOW, cv=only_mine.cv())
        assert review.diagnosis == model.reply["diagnosis"] and review.version == got.version and len(model.calls) == 1
        assert review.fixes == [ReviewFix(area="Skills", reason=ASKED_BY_BOTH, action=KAFKA_FIX["action"], term="Kafka")]
        assert review.text == cv_strength.review_text(review.diagnosis, review.fixes)
        assert review.text.startswith(review.diagnosis + " 1. Skills: ")
        variables, context = model.calls[0]
        assert "<<<UNTRUSTED DATA" in variables["strength"] and "Kafka" in variables["strength"]
        assert context["areas"] == cv_strength.areas_of(got) and context["terms"] == [g.term for g in got.gaps]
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

    def test_a_review_kept_before_the_fixes_still_loads(self, only_mine):  # noqa: F811
        old = {"text": "Your CV averages 6.4 out of 10.", "version": "v-old", "model": "x", "createdAt": "2026-12-04T11:00:00Z"}
        set_kv(only_mine.s, f"{cv_strength.KEY}v-old", old)
        got = cv_strength.kept_for(only_mine.s, "v-old")
        assert got == CvReview(text=old["text"], version="v-old", model="x", created_at=old["createdAt"])
        assert (got.diagnosis, got.fixes) == (None, [])

    def test_nothing_scored_says_so_without_a_call(self, only_mine, monkeypatch):  # noqa: F811
        model = Counts("unused")
        monkeypatch.setattr(cv_strength, "structured", model)
        got = cv_strength.write_review(only_mine.s, strength(only_mine), NOW)
        assert got.model == "none" and "Run a search" in got.text and model.calls == []

    def test_the_demo_reply_passes_the_validator(self):
        context = {**CONTEXT, "demo": {
            "score": "6.4", "jobs": 179, "weakest": "Experience", "weakest_score": "5.1",
            "reason": {"kind": "years", "label": "3+ years of experience", "jobs": 41},
            "gap": {"term": "Kafka", "jobs": 40, "status": "missing"},
            "search": {"title": "AI Engineer", "score": "6.4", "jobs": 179},
        }}  # fmt: skip
        got = CvReviewReply.model_validate(demo.respond("cv.review", {}, context), context=context)
        assert got.diagnosis == DIAGNOSIS.replace(
            "Your CV averages 6.4 out of 10,", "Your CV averages 6.4 out of 10 across the jobs your searches found,"
        )
        assert [(f.area, f.term) for f in got.fixes] == [("Experience", None), ("Skills", "Kafka"), ("Search: AI Engineer", None)]
        assert got.fixes[0].reason == "3+ years of experience: 41 of 179 jobs."


def test_the_routes_answer_in_demo_mode(api):
    before = api.ok("GET", "/cv/strength")
    assert before["jobs"] > 0 and before["score"] is not None and before.get("review") is None
    assert {p["part"] for p in before["parts"]} == {"core", "adjacent", "experience", "eligibility"}
    review = api.ok("POST", "/cv/strength/review")
    assert review["text"].startswith("Your CV averages") and review["version"] == before["version"]
    # 6 Dec (M25): the demo reply passes the same validator as Luna's — a diagnosis and 1–3 fixes.
    assert review["text"].startswith(review["diagnosis"]) and 1 <= len(review["fixes"]) <= 3
    assert isinstance(before["reasons"], list)
    after = api.ok("GET", "/cv/strength")
    assert after["review"] == review and after["reviewStale"] is False
    assert api.ok("POST", "/cv/strength/review?force=true")["createdAt"] >= review["createdAt"]

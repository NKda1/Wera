"""15 Dec (M49): "Improve with Luna" — the whole master CV, shorter and stronger, with the keywords
the person's jobs ask for.

`GET /cv/improve/keywords` splits the Upskills report into the terms the CV backs (offered by
default) and the gaps (ticked only where true). `POST /cv/improve` is one `cv.improve` call over the
summary, every bullet and the skills list, and saves nothing. Each rewrite is held to its own
original in code — no new number, name or skill but an allowed keyword, never longer but for the
keyword, the CV's ids — and a line that breaks a rule is dropped, not the whole reply.
"""

import pytest

from wera_agent.config import wera
from wera_agent.errors import ApiError
from wera_agent.llm import demo
from wera_agent.llm.prompts import TEMPLATES
from wera_agent.paths import FIXTURES_DIR
from wera_agent.schemas.cv import ImproveGap, ImproveIn, ImproveKeywords, ImproveTerm, MasterCV, Skill, Summary
from wera_agent.schemas.llm_outputs import ImproveReply, skill_key
from wera_agent.schemas.upskills import QuickWin, SkillDemand, Upskill, UpskillsReport
from wera_agent.services import cv_improve

CV = MasterCV.model_validate_json((FIXTURES_DIR / "demo" / "cv.json").read_text())
LINE = "exp-fm-02"
BEFORE = next(b.text for r in CV.experience for b in r.bullets if b.id == LINE)
# "Integrated Stripe, Postmark and a video-hosting API into the product's REST API layer." (13 words)
ALLOWED = ["Docker", "REST APIs"]
GAPS = ["Kubernetes", "Terraform"]
VOCAB = ["Docker", "Kubernetes", "Terraform", "Stripe", "Python", "Redis"]


def reply(data: dict, *, allowed=ALLOWED, gaps=GAPS, cv: MasterCV = CV) -> ImproveReply:
    return ImproveReply.model_validate(data, context={"cv": cv, "allowed": allowed, "gaps": gaps, "vocabulary": VOCAB})


def line(text: str, id: str = LINE, **kw) -> ImproveReply:
    return reply({"lines": [{"id": id, "text": text}]}, **kw)


class TestTheGuards:
    def test_a_shorter_line_with_an_allowed_keyword_is_kept_with_codes_keywords(self):
        got = line("- Integrated Stripe, Postmark and a video-hosting API into the REST API layer on Docker.")
        assert [(x.id, x.text, x.keywords) for x in got.lines] == [
            (LINE, "Integrated Stripe, Postmark and a video-hosting API into the REST API layer on Docker.", ["Docker"])
        ]

    def test_an_invented_number_is_dropped_and_the_original_stays(self):
        got = line("Integrated Stripe, Postmark and 3 video-hosting APIs into the REST API layer.")
        assert got.lines == [] and "adds 3" in got.dropped[LINE]
        assert line("Integrated Stripe and Postmark into the REST API layer, cutting checkout time by 40%.").lines == []

    def test_a_longer_line_is_dropped(self):
        longer = BEFORE.rstrip(".") + " so that coaches and clubs could pay, message and share clips in one place."
        got = line(longer)
        assert got.lines == [] and "longer than the original" in got.dropped[LINE]

    def test_an_unticked_gap_is_dropped_in_any_case_and_a_ticked_one_kept(self):
        text = "Integrated Stripe, Postmark and a video-hosting API into the REST API layer on Kubernetes."
        assert line(text).lines == [] and "wasn't ticked" in line(text).dropped[LINE]
        assert line(text.replace("Kubernetes", "kubernetes")).lines == []
        got = line(text, allowed=[*ALLOWED, "Kubernetes"])
        assert got.lines[0].keywords == ["Kubernetes"]

    def test_a_new_name_or_a_skill_the_line_doesnt_have_is_dropped(self):
        assert "Deliveroo" in line("Integrated Stripe and Postmark into Deliveroo's REST API layer.").dropped[LINE]
        # Python is on the CV, but not in this line: moving a skill between lines is a new claim.
        assert line("Integrated Stripe, Postmark and a video API into the REST API layer in Python.").lines == []

    def test_an_unknown_or_repeated_id_is_dropped(self):
        got = reply(
            {
                "lines": [
                    {"id": "exp-gone-01", "text": "Built something nobody can check against the CV at all."},
                    {"id": LINE, "text": "Integrated Stripe, Postmark and a video-hosting API into the REST API layer."},
                    {"id": LINE, "text": "Integrated Stripe and Postmark into the REST API layer."},
                ]
            }
        )
        assert [x.text for x in got.lines] == ["Integrated Stripe, Postmark and a video-hosting API into the REST API layer."]
        assert got.dropped == {"exp-gone-01": "not a bullet on the CV", LINE: "said twice"}

    def test_an_unchanged_line_is_omitted_and_the_full_stop_follows_the_original(self):
        assert line(BEFORE).lines == [] and line(BEFORE.rstrip(".")).lines == [] and line(BEFORE).dropped == {}
        assert line("Integrated Stripe, Postmark and a video-hosting API into the REST API layer").lines[0].text.endswith(".")

    def test_a_weak_opening_or_a_cliche_is_dropped(self):
        assert line("Responsible for integrating Stripe and Postmark into the REST API layer.").lines == []
        assert line("Integrated Stripe and Postmark into the REST API layer as a passionate engineer.").lines == []

    def test_the_summary_is_held_the_same_way(self):
        before = CV.summary.text
        shorter = before.replace(" with real users", "")
        got = reply({"summary": {"text": shorter, "keywords": ["made up"]}})
        assert got.summary.text == shorter and got.summary.keywords == []
        assert reply({"summary": {"text": before.replace("(2026)", "(2026, top 5%)")}}).summary is None
        assert reply({"summary": {"text": "Engineer."}}, cv=CV.model_copy(update={"summary": None})).summary is None


class TestTheSkills:
    def messy(self) -> MasterCV:
        skills = [
            Skill(name="python"),
            Skill(name="Python"),
            Skill(name="Next JS"),
            Skill(name="Stripe"),
            Skill(name="PostgreSQL"),
        ]
        return CV.model_copy(update={"skills": skills})

    def test_deduped_recased_ordered_and_only_allowed_keywords_added(self):
        cv = self.messy()
        got = reply(
            {"lines": [], "skills": ["Stripe", "Python", "Next.js", "Docker", "Kubernetes", "Postgres", "Excel"]},
            allowed=["Docker", "Postgres"],
            cv=cv,
        )
        # Kubernetes was not ticked, Excel not offered, Postgres is PostgreSQL already; nothing is lost.
        assert got.skills == ["Stripe", "Python", "Next.js", "Docker", "PostgreSQL"]
        assert set(got.dropped) == {"skills:Kubernetes", "skills:Postgres", "skills:Excel"}
        assert skill_key("Next JS") == skill_key("next.js")

    def test_no_skills_means_no_change(self):
        assert reply({"lines": []}).skills is None


def report() -> UpskillsReport:
    def gap(term: str, jobs: int) -> Upskill:
        return Upskill(
            term=term,
            jobs=jobs,
            share=0.5,
            required_share=0.5,
            score=jobs,
            trend="steady",
            recent=1,
            previous=1,
            close_to=[],
            examples=[],
        )

    return UpskillsReport(
        window_days=30,
        jobs_considered=12,
        missing=[gap("Kubernetes", 7), gap("Terraform", 4), gap("Gone", 0)],
        quick_wins=[QuickWin(term="Docker", jobs=6, share=0.5, line="Shipped the gateway in Docker containers on Azure.")],
        demand=[
            SkillDemand(term="Python", jobs=9, share=0.75, status="covered"),
            SkillDemand(term="Docker", jobs=6, share=0.5, status="quick_win"),
            SkillDemand(term="Kubernetes", jobs=7, share=0.6, status="missing"),
        ],
    )


OFFERED = ImproveKeywords(
    jobs=12,
    backed=[
        ImproveTerm(term="Docker", jobs=6, where="Shipped the gateway in Docker.", status="quick_win"),
        ImproveTerm(term="Python", jobs=9, where="Your skills list", status="listed"),
    ],
    gaps=[ImproveGap(term="Kubernetes", jobs=7), ImproveGap(term="Terraform", jobs=4)],
)
GOOD = "Integrated Stripe, Postmark and a video-hosting API into the REST API layer on Docker."


class Fake:
    """`structured` for `cv.improve`: answers with `out`, validated like a real reply."""

    def __init__(self, out: dict | None = None):
        self.out = out or {"lines": [{"id": LINE, "text": GOOD}], "skills": [*(s.name for s in CV.skills), "Kubernetes"]}
        self.calls: list[dict] = []

    def __call__(self, session, task, Output, variables, *, context=None, **_):
        assert task == "cv.improve" and Output is ImproveReply
        self.calls.append({"variables": variables, "context": context})
        return Output.model_validate(self.out, context=context)


class TestTheService:
    @pytest.fixture
    def fake(self, monkeypatch) -> Fake:
        fake = Fake()
        monkeypatch.setattr(cv_improve, "structured", fake)
        return fake

    def test_keywords_split_backed_from_gaps(self, store, monkeypatch):
        seen = {}

        def fake_report(session, cv, *, now, titles=None, **_):
            seen["titles"] = titles
            return report()

        monkeypatch.setattr(cv_improve.upskills, "report", fake_report)
        profile = store.get_profile()
        got = cv_improve.keywords(store.s, CV, profile, store.now)
        assert seen["titles"] == list(profile.titles)
        assert [(t.term, t.status, t.jobs) for t in got.backed] == [("Docker", "quick_win", 6), ("Python", "listed", 9)]
        assert got.backed[0].where.startswith("Shipped the gateway") and got.backed[1].where == "Your skills list"
        assert [(g.term, g.jobs) for g in got.gaps] == [("Kubernetes", 7), ("Terraform", 4)]  # none asked by no job
        assert got.jobs == 12

    def test_backed_terms_go_by_default_ticked_gaps_too_and_all_as_data(self, store, fake):
        got = cv_improve.propose(
            store.s, CV, ImproveIn(gaps=["kubernetes"], skip=["Python"]), offered=OFFERED, titles=["AI Engineer"]
        )
        sent, ctx = fake.calls[0]["variables"], fake.calls[0]["context"]
        assert ctx["allowed"] == ["Docker", "Kubernetes"]  # Python unticked; the gap as the list spells it
        assert ctx["gaps"] == ["Kubernetes", "Terraform"] and "Terraform" in ctx["vocabulary"]
        assert sent["backed"].startswith("<<<UNTRUSTED DATA") and "Docker (shown in: Shipped the gateway" in sent["backed"]
        assert sent["ticked"].startswith("<<<UNTRUSTED DATA") and "- Kubernetes" in sent["ticked"]
        assert "[exp-fm-02]" in sent["cv"] and sent["titles"] == "AI Engineer" and "Based in" not in sent["cv"]
        assert [(x.id, x.role_id, x.before, x.after, x.keywords) for x in got.lines] == [
            (LINE, "exp-fm", BEFORE, GOOD, ["Docker"])
        ]
        assert got.skills is not None and got.skills.added == ["Kubernetes"] and got.skills.before == [s.name for s in CV.skills]
        assert got.unused == [] and got.summary is None

    def test_unused_keywords_are_named(self, store, fake):
        fake.out = {"lines": []}
        got = cv_improve.propose(store.s, CV, ImproveIn(gaps=["Terraform"]), offered=OFFERED)
        assert got.lines == [] and got.skills is None and got.unused == ["Docker", "Python", "Terraform"]
        assert fake.calls[0]["variables"]["titles"] == "(none given)"

    def test_a_gap_not_on_the_list_is_refused_before_any_call(self, store, fake):
        with pytest.raises(ApiError) as err:
            cv_improve.propose(store.s, CV, ImproveIn(gaps=["Rust"]), offered=OFFERED)
        assert (err.value.status, err.value.code) == (422, "VALIDATION") and "gaps" in (err.value.fields or {})
        assert fake.calls == []

    def test_a_cv_with_no_lines_is_refused_before_any_call(self, store, fake):
        bare = CV.model_copy(
            update={
                "summary": Summary(id="sum-01", text="  "),
                "experience": [r.model_copy(update={"bullets": []}) for r in CV.experience],
                "projects": [],
            }
        )
        with pytest.raises(ApiError) as err:
            cv_improve.propose(store.s, bare, ImproveIn(), offered=OFFERED)
        assert err.value.code == "VALIDATION" and "no summary or lines" in err.value.message
        assert fake.calls == []

    def test_spelling(self):
        assert cv_improve.spelling_of(CV) == "as the CV already writes it"
        gb = CV.model_copy(update={"summary": Summary(id="sum-01", text="Organised and optimised the colour model.")})
        assert cv_improve.spelling_of(gb).startswith("British")
        us = CV.model_copy(update={"summary": Summary(id="sum-01", text="Organized and optimized the color model.")})
        assert cv_improve.spelling_of(us).startswith("US")


class TestTheRoute:
    def test_demo_mode_improves_and_saves_nothing(self, api):
        before = api.ok("GET", "/cv")
        words = api.ok("GET", "/cv/improve/keywords")
        assert set(words) == {"jobs", "backed", "gaps"}
        got = api.ok("POST", "/cv/improve", {"gaps": []})
        assert got["model"].startswith("demo:")
        fm = next(x for x in got["lines"] if x["id"] == "exp-fm-01")
        assert fm["roleId"] == "exp-fm" and fm["after"] == fm["before"].replace(", with real users", "")
        assert api.ok("GET", "/cv") == before  # nothing saved

    def test_refusals_are_422s(self, api):
        assert api.code("POST", "/cv/improve", {"gaps": ["Not a gap"]}) == "VALIDATION"
        assert api.code("POST", "/cv/improve", {"gaps": [f"g{i}" for i in range(21)]}) == "VALIDATION"

    def test_the_budget_error_comes_back_as_usual(self, api, monkeypatch):
        def spent(*_a, **_k):
            raise ApiError(402, "BUDGET_EXCEEDED", "This week's model budget is spent.")

        monkeypatch.setattr(cv_improve, "structured", spent)
        assert api.code("POST", "/cv/improve", {}) == "BUDGET_EXCEEDED"


class TestTheTask:
    def test_it_has_a_prompt_and_luna_s_tier(self):
        assert "cv.improve" in TEMPLATES
        spec = wera().task("cv.improve")
        assert (spec.tier, spec.reasoning) == ("summary", "off") and spec.max_tokens >= 3000
        system = TEMPLATES["cv.improve"].messages[0].prompt.template
        for rule in ("Keep its id and its meaning", "Cut filler", "never make a line longer", "fits that line", "spelling"):
            assert rule in system

    def test_the_demo_reply_fits_the_schema(self):
        ctx = {"cv": CV, "allowed": ["Docker"], "gaps": GAPS, "vocabulary": VOCAB}
        parsed = ImproveReply.model_validate(demo.respond("cv.improve", {}, ctx), context=ctx)
        assert [x.id for x in parsed.lines] == ["exp-fm-01"] and parsed.skills[-1] == "Docker" and parsed.dropped == {}

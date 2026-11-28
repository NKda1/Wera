"""CV-10…12 (23 Nov): the master CV editor's live preview and its insights.

The preview renders the CV in the editor — saved or not — through the RenderCV path a pack's CV
file uses, and checks each line; it never saves and never fails on a half-typed CV. The insights
say how the saved CV performs against the recent jobs: per line, per skill, and as a whole.
"""

import pytest

from wera_agent.clock import iso, now_ms
from wera_agent.domain import writing
from wera_agent.export import cv_yaml
from wera_agent.nodes import fit
from wera_agent.schemas.jobs import FitEvidence, Job, JobKeyword, JobSource, Location, SubScore
from wera_agent.services import cv_insights, upskills
from wera_agent.services.store import save_job

NOW = now_ms()


def job(i: int) -> Job:
    at = iso(NOW)
    return Job.model_validate(
        {
            "id": f"job-cvi-{i}", "dedupe_key": f"url:https://cvi.example/{i}", "title": f"Platform Engineer {i}",
            "company": f"Cvico {i}", "location": Location(city="London", raw="London"), "remote": None,
            "description_md": "x" * 300, "description_status": "full", "apply_url": f"https://cvi.example/{i}",
            "sources": [JobSource(channel="board_search", detail="cvi.example", seen_at=at)], "language": "en",
            "first_seen": at, "last_seen": at, "status": "new",
        }
    )  # fmt: skip


def scored(store, i: int, *terms: str, category: str = "tool") -> None:
    j = job(i)
    save_job(store.s, j, questions=[])
    sub = SubScore(score=6, job_quote="", cv_bullet_ids=[])
    evidence = FitEvidence(
        core=sub, adjacent=sub, experience=sub, eligibility=sub, reason="", job_quote="", cv_bullet_ids=[], model="demo",
        keywords=[JobKeyword(term=t, weight="required", category=category) for t in terms],
    )  # fmt: skip
    fit.save_evidence(store.s, j, evidence, cv_version=store.cv().version, now=NOW)


# ---- the line checks ----


class TestLineChecks:
    def test_a_weak_opening_and_no_figure(self):
        c = cv_insights.line_check("Responsible for the weekly reporting pack for the finance team.")
        assert c.issues == ["weak_verb", "no_number"] and c.weak_phrase == "Responsible for" and "Led" in c.suggestions

    def test_a_strong_line_has_nothing_to_say(self):
        c = cv_insights.line_check("Cut month-end close from 9 days to 5 by automating 40 reconciliations in Python.")
        assert c.issues == [] and c.words == 14

    @pytest.mark.parametrize(
        "text,issue",
        [("Built dashboards.", "too_short"), ("Built " + "very " * 40 + "large dashboards for 12 teams.", "too_long")],
    )
    def test_length_is_a_check(self, text, issue):
        assert issue in cv_insights.line_check(text).issues

    def test_the_bounds(self):
        assert writing.BULLET_WORDS == (6, 32)
        assert writing.bullet_length("one two three four five six") == (6, None)

    def test_the_summary_is_measured_whole_not_as_a_line(self, demo_cv):
        checks = cv_insights.line_checks(demo_cv)
        assert demo_cv.summary and demo_cv.summary.id not in checks
        assert set(checks) == {b.id for r in [*demo_cv.experience, *demo_cv.projects] for b in r.bullets}

    def test_a_master_list_over_fifteen_is_choice_not_a_fault(self):
        assert cv_insights.skills_target(18).ok and "up to 15" in cv_insights.skills_target(18).message
        assert not cv_insights.skills_target(5).ok


class TestTheGeneralCv:
    def test_every_line_with_text_and_the_whole_skills_list(self, demo_cv):
        demo_cv.experience[0].bullets[0].text = "  "
        doc = cv_yaml.general(demo_cv)
        cited = [b.source_ids[0] for s in doc.sections for i in s.items for b in i.bullets]
        assert demo_cv.experience[0].bullets[0].id not in cited
        assert len(cited) == sum(len(r.bullets) for r in [*demo_cv.experience, *demo_cv.projects]) - 1
        assert doc.skills == [s.name for s in demo_cv.skills] and doc.summary.text == demo_cv.summary.text

    def test_it_renders_through_the_pack_path(self, demo_cv):
        document, unresolved = cv_yaml.build(cv_yaml.general(demo_cv), demo_cv)
        assert unresolved == [] and document["cv"]["sections"]["Skills"]

    @pytest.mark.parametrize("place,size", [("London", "a4"), ("Austin, TX", "us-letter"), ("", "a4")])
    def test_paper_follows_where_the_person_is(self, demo_cv, place, size):
        demo_cv.person.location = place
        assert cv_yaml.master_page_size(demo_cv) == size


# ---- POST /cv/preview ----


class TestPreview:
    def test_it_renders_the_cv_in_the_editor(self, api):
        cv = api.ok("GET", "/cv")
        cv["experience"][0]["bullets"][0]["text"] = "Responsible for an unsaved line."
        out = api.ok("POST", "/cv/preview", cv)
        assert out["issues"] == [] and out["pages"][0].startswith("data:image/png;base64,")
        first = cv["experience"][0]["bullets"][0]["id"]
        assert "weak_verb" in out["lines"][first]["issues"]
        assert out["summary"]["count"] > 0 and out["skills"]["count"] == len(cv["skills"])

    def test_the_lines_alone_when_the_pane_is_closed(self, api):
        out = api.ok("POST", "/cv/preview?pages=false", api.ok("GET", "/cv"))
        assert out["pages"] == [] and out["issues"] == [] and out["lines"]

    def test_it_never_saves(self, api):
        before = api.ok("GET", "/cv")
        edited = {**before, "summary": {"id": "sum-01", "text": "A preview, not a save."}}
        for _ in range(3):  # the editor asks again on every pause in typing
            api.ok("POST", "/cv/preview", edited)
        assert api.ok("GET", "/cv") == before

    def test_a_half_typed_cv_answers_with_issues_not_an_error(self, api):
        cv = api.ok("GET", "/cv")
        cv["experience"][0]["title"] = ""
        status, out = api("POST", "/cv/preview", cv)
        assert status == 200 and out["pages"] == []
        assert out["issues"] == [{"message": "Add a title", "where": "experience.0.title"}]

    def test_a_skill_link_or_language_being_added_doesnt_stop_it(self, api):
        cv = api.ok("GET", "/cv")
        cv["skills"].append({"name": "", "level": "proficient"})
        cv["person"]["links"].append({"label": "", "url": ""})
        cv["languages"].append({"name": "", "level": ""})
        out = api.ok("POST", "/cv/preview", cv)
        assert out["issues"] == [] and out["pages"]

    def test_the_contact_details_are_printed_but_never_in_the_answer_twice(self, api):
        # The pages carry them (a picture); nothing else in the answer does.
        out = api.ok("POST", "/cv/preview", api.ok("GET", "/cv"))
        text = str({k: v for k, v in out.items() if k != "pages"})
        assert "jordan.ellery@example.com" not in text and "7700" not in text

    def test_no_model_is_called(self, api):
        from sqlalchemy import func, select

        from wera_agent.db.models import LlmCallRow
        from wera_agent.db.session import transaction

        def calls() -> int:
            with transaction() as session:
                return int(session.scalar(select(func.count()).select_from(LlmCallRow)) or 0)

        before = calls()
        api.ok("POST", "/cv/preview", api.ok("GET", "/cv"))
        api.ok("GET", "/cv/insights")
        assert calls() == before


# ---- GET /cv/insights ----


class TestInsights:
    def test_a_line_carries_the_keywords_its_text_shows(self, api, store):
        scored(store, 1, "FastAPI", "Kafka")
        scored(store, 2, "FastAPI")
        scored(store, 3, "Kafka")
        store.s.commit()
        out = api.ok("GET", "/cv/insights")
        gateway_line = out["lines"]["exp-idsu-01"]  # "Built a FastAPI API gateway…"
        assert "FastAPI" in gateway_line["terms"] and gateway_line["jobs"] >= 2
        assert "Kafka" not in gateway_line["terms"]

    def test_tags_dont_count_because_they_dont_print(self, store):
        cv = store.cv()
        cv.experience[0].bullets[2].tags = ["kafka"]
        scored(store, 4, "Kafka")
        report = upskills.report(store.s, cv, now=NOW)
        out = cv_insights.build(store.s, cv, now=NOW, report=report)
        assert "Kafka" not in out.lines[cv.experience[0].bullets[2].id].terms

    def test_a_skill_says_how_many_jobs_ask_for_it_under_any_spelling(self, api, store):
        scored(store, 5, "PostgreSQL")
        scored(store, 6, "Postgres")
        store.s.commit()
        skills = {s["name"]: s for s in api.ok("GET", "/cv/insights")["skills"]}
        assert skills["PostgreSQL"]["jobs"] >= 2 and skills["PostgreSQL"]["category"] == "tool"
        assert list(skills) == [s["name"] for s in api.ok("GET", "/cv")["skills"]]  # the CV's order

    def test_quick_wins_are_suggested_and_never_one_already_listed(self, api, store):
        # "Azure AI Foundry" is in a line of the demo CV, not in its skills list.
        scored(store, 7, "Azure")
        scored(store, 8, "Azure", "Python")
        store.s.commit()
        out = api.ok("GET", "/cv/insights")
        azure = next(s for s in out["suggestions"] if s["term"] == "Azure")
        assert azure["jobs"] >= 2 and "Azure" in azure["line"]
        listed = {s["name"].lower() for s in api.ok("GET", "/cv")["skills"]}
        assert not {s["term"].lower() for s in out["suggestions"]} & listed

    def test_the_readiness_strip(self, api, store):
        out = api.ok("GET", "/cv/insights")
        r = out["readiness"]
        assert r["lines"] == 7 and 0 <= r["actionShare"] <= 1 and 0 <= r["numberShare"] <= 1
        assert 0 <= r["listedShare"] <= r["shownShare"] <= 1
        assert r["skills"]["count"] == 13 and out["skillsLimit"] == 15
        assert out["cvVersion"] == api.ok("GET", "/cv")["version"]

    def test_the_packs_ats_scores_are_averaged(self, api):
        out = api.ok("GET", "/cv/insights")["readiness"]
        assert out["packs"] >= 1 and 0 <= out["atsAverage"] <= 100  # the demo has drafted packs

    def test_a_save_moves_the_insights_and_deletes_nothing(self, api):
        cv = api.ok("GET", "/cv")
        cv["skills"].append({"name": "Kubernetes"})
        api.ok("PUT", "/cv", cv)
        out = api.ok("GET", "/cv/insights")
        assert out["cvVersion"] == cv["version"] + 1 and out["skills"][-1]["name"] == "Kubernetes"
        assert len(out["skills"]) == len(cv["skills"])

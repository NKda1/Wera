"""6 Dec (M18): a tailored CV mirrors the master CV's structure.

Two live packs came out unusable beside the applicant's own one-page CV: projects listed under
Experience (once above the ITU job, once under both headings), CPI, Goldman Sachs and the Kenya
Mission dropped, and the skills flattened to one capped line led by the post's wording, with
synthesised items like "automated testing (unit testing)". The applicant chose to mirror their
master CV: every role and project, each in its own section, in their order, one to three lines
each; skills one line per their own group; one page.

The CV here is theirs in shape — four roles with 2+1+1+1 lines, two projects with 2+1, five
skill groups — with lines of the length theirs are.
"""

import pytest

from wera_agent.export import cv_yaml
from wera_agent.llm.demo import PackInput
from wera_agent.llm.prompts import cv_text
from wera_agent.nodes import ats, tailor
from wera_agent.schemas.cv import Bullet, Education, Link, MasterCV, Person, Role, Skill, Summary
from wera_agent.schemas.jobs import FitEvidence, Job, JobKeyword
from wera_agent.schemas.llm_outputs import TailorSelection
from wera_agent.services.demo_data import seed_to_job

GROUPS = {
    "Languages": ["Python", "TypeScript", "JavaScript", "SQL", "C#"],
    "Frameworks": ["FastAPI", "Node.js", ".NET", "React", "Next.js"],
    "AI & agents": ["LangChain", "Pydantic", "Whisper", "Ollama", "Claude Code", "Codex"],
    "Infrastructure": ["Docker", "Kubernetes", "CI/CD", "Git", "GitHub", "Postman", "unit testing"],
    "Data": ["PostgreSQL", "SQLite", "Redis"],
}


def _b(id_: str, text: str) -> Bullet:
    return Bullet(id=id_, text=text, tags=[])


def master() -> MasterCV:
    return MasterCV(
        version=7,
        person=Person(
            name="Nygel Kitheka", headline="AI engineer", location="London", links=[Link(label="GitHub", url="github.com/nkda1")]
        ),
        summary=Summary(
            id="sum-01",
            text=(
                "Computer Science graduate and AI engineer who builds production agent systems end to end: a "
                "LangGraph job-application agent with a FastAPI back end and a Next.js front end, an LLM "
                "gateway that keeps personal data out of prompts at the ITU, and a live scouting platform with "
                "paying users. Works across Python, TypeScript and C#, and ships with tests, CI and telemetry."
            ),
        ),
        experience=[
            Role(
                id="exp-itu",
                title="AI Intern",
                org="International Telecommunication Union (ITU)",
                location="Geneva",
                start="2025",
                end="present",
                bullets=[
                    _b(
                        "exp-itu-01",
                        "Built a FastAPI gateway that scans prompts for personal data with regex, spaCy and Presidio "
                        "before they reach third-party LLMs, cutting manual review of outbound prompts across three teams.",
                    ),
                    _b(
                        "exp-itu-02",
                        "Wrote unit tests and a CI pipeline in GitHub Actions for the gateway's redaction rules, and "
                        "documented them for the security team that now maintains them.",
                    ),
                    _b(
                        "exp-itu-03",
                        "Prototyped a Whisper and Ollama transcription service for meeting notes that runs entirely "
                        "on the organisation's own hardware, with no audio leaving the building.",
                    ),
                ],
            ),
            Role(
                id="exp-kenya",
                title="Intern",
                org="Permanent Mission of Kenya to the UN",
                location="Geneva",
                start="2024-06",
                end="2024-09",
                bullets=[
                    _b(
                        "exp-kenya-01",
                        "Drafted briefing notes on digital-standards negotiations for the delegation and tracked "
                        "member-state positions across four ITU study groups in a shared SQL database.",
                    ),
                    _b("exp-kenya-02", "Summarised plenary sessions for the ambassador within a day of each meeting."),
                ],
            ),
            Role(
                id="exp-cpi",
                title="Data Analyst Intern",
                org="CPI",
                location="London",
                start="2023-06",
                end="2023-09",
                bullets=[
                    _b(
                        "exp-cpi-01",
                        "Automated a weekly reporting process in Python and SQL that pulled from five sources, saving "
                        "the analytics team about six hours a week and removing a manual copy-paste step.",
                    )
                ],
            ),
            Role(
                id="exp-gs",
                title="Spring Week",
                org="Goldman Sachs",
                location="London",
                start="2022-04",
                end="2022-04",
                bullets=[
                    _b(
                        "exp-gs-01",
                        "Selected for the engineering spring programme; built a small React dashboard for a trading "
                        "desk's internal metrics with a team of four and presented it to the desk's engineers.",
                    )
                ],
            ),
        ],
        projects=[
            Role(
                id="prj-euroscout",
                title="full-stack scouting platform (live, private repo)",
                org="EuroScout Pro",
                start="2024",
                end="present",
                bullets=[
                    _b(
                        "prj-euroscout-01",
                        "Built and run a scouting platform for grassroots basketball clubs in Europe on Next.js, "
                        "PostgreSQL and Stripe, with paying users and a TypeScript API behind it.",
                    ),
                    _b(
                        "prj-euroscout-02",
                        "Added a LangChain agent in Python that drafts weekly scouting summaries from coach notes, "
                        "which coaches review before anything is sent to players.",
                    ),
                ],
            ),
            Role(
                id="prj-wera",
                title="LangGraph job-application agent",
                org="Wera Flow",
                start="",
                end="",
                bullets=[
                    _b(
                        "prj-wera-01",
                        "Designed a LangGraph agent with a FastAPI back end and a Next.js front end that finds jobs, "
                        "scores fit and drafts a tailored CV and letter, with Docker, Redis and Logfire telemetry.",
                    )
                ],
            ),
        ],
        education=[Education(id="edu-01", degree="BSc (Hons) Computer Science", institution="University of London", end="2025")],
        skills=[Skill(name=name, group=group) for group, names in GROUPS.items() for name in names],
        languages=[],
    )


KEYWORDS = [
    JobKeyword(term="Python", weight="required", category="hard_skill"),
    JobKeyword(term="Docker", weight="required", category="tool"),
    JobKeyword(term="Kubernetes", weight="nice", category="tool"),
    JobKeyword(term="React", weight="nice", category="tool"),
    JobKeyword(term="automated testing", weight="nice", category="methodology"),
]


@pytest.fixture
def seeded(demo_jobs) -> tuple[Job, FitEvidence]:
    job, evidence, _ = seed_to_job(demo_jobs["shortlist"][0], 0)
    return job, evidence.model_copy(update={"keywords": list(KEYWORDS)})


@pytest.fixture
def make_input(seeded):
    def make(cv: MasterCV | None = None) -> PackInput:
        job, evidence = seeded
        return PackInput(job=job, evidence=evidence, questions=[], cv=cv or master(), cv_pages=1)

    return make


# The reply two live packs were like: projects under Experience first and again under Projects,
# and CPI, Goldman Sachs and the Kenya Mission left out.
BAD_REPLY = {
    "summaryId": "sum-01",
    "experience": [
        {"roleId": "prj-euroscout", "bulletIds": ["prj-euroscout-02", "prj-euroscout-01"]},
        {"roleId": "prj-wera", "bulletIds": ["prj-wera-01"]},
        {"roleId": "exp-itu", "bulletIds": ["exp-itu-01", "exp-itu-02", "exp-itu-03"]},
    ],
    "projects": [{"roleId": "prj-euroscout", "bulletIds": ["prj-euroscout-01"]}],
    "skills": ["Python", "Docker"],
    "omittedBulletIds": [],
}


@pytest.fixture
def drafted(monkeypatch, make_input):
    """`tailor.tailor` with the model's reply faked, then the same steps `drafting.step_cv` runs."""
    from wera_agent.db.session import transaction

    def fake(session, task, schema, inputs, **kw):  # noqa: ANN001, ANN003, ANN202
        assert task == "cv.tailor"
        assert "budget" not in inputs
        return schema.model_validate(BAD_REPLY, context=kw.get("context"))

    monkeypatch.setattr(tailor, "structured", fake)
    inp = make_input()
    with transaction() as session:
        doc = tailor.tailor(session, inp)
    doc = ats.place_required(doc, cv=inp.cv, evidence=inp.evidence)
    doc = ats.reconcile_skills(doc, cv=inp.cv, evidence=inp.evidence, cv_pages=1, threshold=0.75)
    return ats.fit_page(doc, cv=inp.cv, evidence=inp.evidence, cv_pages=1), inp


class TestStructure:
    def test_every_role_once_in_its_own_section_in_master_order(self, drafted):
        doc, inp = drafted
        assert [s.kind for s in doc.sections] == ["experience", "projects"]
        assert [i.role_id for i in doc.sections[0].items] == ["exp-itu", "exp-kenya", "exp-cpi", "exp-gs"]
        assert [i.role_id for i in doc.sections[1].items] == ["prj-euroscout", "prj-wera"]

    def test_every_role_has_one_to_three_lines_copied_verbatim(self, drafted):
        doc, inp = drafted
        lines = {b.id: b.text for r in [*inp.cv.experience, *inp.cv.projects] for b in r.bullets}
        for item in (i for s in doc.sections for i in s.items):
            assert 1 <= len(item.bullets) <= ats.LINES_PER_ROLE, item.role_id
            for b in item.bullets:
                assert b.text == lines[b.source_ids[0]] and b.source_ids[0].startswith(item.role_id)

    def test_the_models_order_is_kept_within_a_role(self, drafted):
        doc, _ = drafted
        euroscout = doc.sections[1].items[0]
        assert euroscout.bullets[0].source_ids == ["prj-euroscout-02"]

    def test_a_left_out_role_shows_its_line_with_most_keywords(self, drafted):
        """The Kenya Mission's first line names SQL, its second nothing the post asks for; with
        neither asked for, it is the first — the line the person put first."""
        doc, _ = drafted
        kenya = doc.sections[0].items[1]
        assert [b.source_ids[0] for b in kenya.bullets] == ["exp-kenya-01"]

    def test_left_out_lists_every_master_line_not_shown(self, drafted):
        doc, inp = drafted
        shown = {i for s in doc.sections for it in s.items for b in it.bullets for i in b.source_ids}
        every = {b.id for r in [*inp.cv.experience, *inp.cv.projects] for b in r.bullets}
        assert set(doc.omitted_bullet_ids) == every - shown
        assert len(doc.omitted_bullet_ids) == len(set(doc.omitted_bullet_ids))

    def test_it_fits_one_page(self, drafted):
        doc, inp = drafted
        assert ats.estimate_pages(doc, inp.cv) <= 1.0


class TestSkills:
    def test_grouped_in_master_group_order_with_asked_skills_first(self, drafted):
        doc, _ = drafted
        assert [g.label for g in doc.skill_groups] == list(GROUPS)
        by = {g.label: g.items for g in doc.skill_groups}
        assert by["Languages"] == ["Python", "TypeScript", "JavaScript", "SQL", "C#"]
        assert by["Frameworks"] == ["React", "FastAPI", "Node.js", ".NET", "Next.js"]
        assert by["Infrastructure"][:2] == ["Docker", "Kubernetes"]
        # Every master skill, once; nothing synthesised.
        assert sorted(doc.skills) == sorted(n for names in GROUPS.values() for n in names)
        assert doc.skills == [i for g in doc.skill_groups for i in g.items]
        assert not any("(" in s for s in doc.skills)

    def test_a_term_backed_under_another_name_shows_the_cvs_name_and_still_counts(self, drafted):
        """ "automated testing" was written as "automated testing (unit testing)". The CV's own
        "unit testing" now stands, and the ATS report still credits the term."""
        doc, inp = drafted
        report = ats.build_ats(doc, cv=inp.cv, evidence=inp.evidence, cv_pages=1, job=inp.job)
        by = {k.term: k for k in report.keywords}
        assert "unit testing" in doc.skills
        assert all(k.matched for k in by.values()), [k.term for k in by.values() if not k.matched]

    def test_the_posts_spelling_only_when_it_is_the_skills_alias(self, make_input):
        cv = master()
        k8s = next(s for s in cv.skills if s.name == "Kubernetes")
        k8s.name, k8s.aliases = "K8s", ["Kubernetes"]
        inp = make_input(cv)
        doc = ats.reconcile_skills(cv_yaml.general(cv), cv=cv, evidence=inp.evidence, cv_pages=1, threshold=1.0)
        assert "Kubernetes" in doc.skills and "K8s" not in doc.skills

    def test_a_cv_without_groups_keeps_the_single_line(self, make_input):
        cv = master()
        for s in cv.skills:
            s.group = None
        inp = make_input(cv)
        doc = ats.reconcile_skills(cv_yaml.general(cv), cv=cv, evidence=inp.evidence, cv_pages=1, threshold=1.0)
        assert doc.skill_groups == [] and doc.skills
        assert not any("(" in s for s in doc.skills)

    def test_trimming_for_the_page_never_drops_an_asked_skill(self, make_input):
        cv = master()
        inp = make_input(cv)
        doc = ats.reconcile_skills(cv_yaml.general(cv), cv=cv, evidence=inp.evidence, cv_pages=1, threshold=1.0)
        while ats._trim_skill(doc, inp.evidence):
            pass
        assert {"Python", "Docker", "Kubernetes", "React", "unit testing"} <= set(doc.skills)
        assert doc.skills == [i for g in doc.skill_groups for i in g.items]


class TestPageEstimate:
    def test_the_applicants_own_one_page_cv_is_estimated_at_one_page(self):
        """Their file: 4-line summary, 2+1+1+1 role lines, 2+1 project lines, one degree, five
        skill lines — one page. The old constants put it at 1.3, so the fit step would have cut
        lines the page had room for."""
        cv = master()
        doc = cv_yaml.general(cv)
        for item in doc.sections[0].items:
            item.bullets = item.bullets[: 2 if item.role_id == "exp-itu" else 1]
        assert ats.estimate_pages(doc, cv) <= 1.0

    def test_fit_trims_the_longest_roles_last_line_first_never_a_roles_last(self, make_input):
        cv = master()
        doc = cv_yaml.general(cv)  # every line: over a page
        inp = make_input(cv)
        assert ats.estimate_pages(doc, cv) > 1.0
        fitted = ats.fit_page(doc, cv=cv, evidence=inp.evidence, cv_pages=1)
        assert ats.estimate_pages(fitted, cv) <= 1.0
        assert all(it.bullets for s in fitted.sections for it in s.items)
        assert "exp-itu-03" in fitted.omitted_bullet_ids

    def test_the_estimate_agrees_with_the_rendered_pdf(self, make_input):
        """What the estimate is fitted to: RenderCV's own page count, every line (over) and fitted."""
        from datetime import UTC, datetime

        from wera_agent.export import cv_pdf
        from wera_agent.schemas.cv import Contact

        cv = master()
        contact = Contact(email="nygel@example.com", phone="+44 7700 900123")
        on = datetime(2026, 12, 6, tzinfo=UTC)

        def pages(doc) -> int:  # noqa: ANN001
            return cv_pdf.page_count(cv_pdf.render(cv_yaml.build(doc, cv)[0], contact, on=on))

        full = cv_yaml.general(cv)
        assert pages(full) == 2
        assert pages(ats.fit_page(full, cv=cv, evidence=make_input(cv).evidence, cv_pages=1)) == 1


class TestTailorSelection:
    def test_a_misfiled_project_is_moved_and_a_duplicate_merged(self):
        cv = master()
        out = TailorSelection.model_validate(BAD_REPLY, context={"cv": cv})
        assert [p.role_id for p in out.experience] == ["exp-itu"]
        assert [p.role_id for p in out.projects] == ["prj-euroscout", "prj-wera"]
        assert out.projects[0].bullet_ids == ["prj-euroscout-02", "prj-euroscout-01"]


class TestPromptAndFile:
    def test_cv_text_prints_a_project_by_its_name_never_as_a_job(self):
        text = cv_text(master())
        assert "- EuroScout Pro: full-stack scouting platform (live, private repo)" in text
        assert " at EuroScout Pro" not in text and " at Wera Flow" not in text
        assert "- AI Intern at International Telecommunication Union (ITU), Geneva" in text

    def test_the_file_prints_projects_name_first_and_skills_by_group(self, drafted):
        doc, inp = drafted
        document, unresolved = cv_yaml.build(doc, inp.cv)
        sections = document["cv"]["sections"]
        assert unresolved == []
        assert [e["company"] for e in sections["Experience"]][1:] == [
            "Permanent Mission of Kenya to the UN",
            "CPI",
            "Goldman Sachs",
        ]
        assert [e["name"] for e in sections["Projects"]] == [
            "EuroScout Pro, full-stack scouting platform (live, private repo)",
            "Wera Flow, LangGraph job-application agent",
        ]
        assert "start_date" not in sections["Projects"][1]  # undated
        assert sections["Projects"][0]["start_date"] == "2024" and sections["Projects"][0]["end_date"] == "present"
        assert sections["Skills"][0] == {"label": "Languages", "details": "Python, TypeScript, JavaScript, SQL, C#"}
        cv_yaml.validate(document)  # RenderCV takes it
        blocks = cv_yaml.blocks(document)
        assert any(b.t == "body" and b.text.startswith("Languages: Python, TypeScript") for b in blocks)
        assert any(b.t == "row" and b.text == "EuroScout Pro, full-stack scouting platform (live, private repo)" for b in blocks)

    def test_the_builder_files_a_misfiled_project_under_projects_once(self, drafted):
        doc, inp = drafted
        bad = doc.model_copy(deep=True)
        bad.sections[0].items.insert(0, bad.sections[1].items[0].model_copy(deep=True))
        document, _ = cv_yaml.build(bad, inp.cv)
        sections = document["cv"]["sections"]
        assert all("company" in e for e in sections["Experience"])
        assert len(sections["Projects"]) == 2

    def test_the_file_reads_back_as_the_same_roles(self, drafted):
        doc, inp = drafted
        document, _ = cv_yaml.build(doc, inp.cv)
        back = cv_yaml.as_tailored(document, doc, inp.cv)
        assert [[i.role_id for i in s.items] for s in back.sections] == [[i.role_id for i in s.items] for s in doc.sections]
        assert [g.label for g in back.skill_groups] == list(GROUPS)

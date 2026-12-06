"""3 Dec: the law CV's packs showed 0% ATS coverage. Four causes, each held here.

1. Skills split inside brackets on import ("Legal Research (Lexis+", "Westlaw UK", "Practical Law)"),
   repaired by `cv_build.repair_skills` and `wera cv repair-skills`.
2. A post's verb phrase ("draft legal documents") never literally on a CV that drafted share
   purchase agreements: `vocab.backs_term` decides backing by meaning, `matched` stays literal.
3. `keywords.extract` marking every term required: capped at `REQUIRED_SHARE`.
4. A pack drafted for an older CV, never measured again: `POST /applications/{id}/ats/recheck`.
"""

import pytest
from sqlalchemy import func, select

from wera_agent.db.models import DocumentRow, MasterCvRow
from wera_agent.db.session import owned, transaction
from wera_agent.domain.cv_build import repair_skills, to_master_cv
from wera_agent.domain.vocab import backs_term, master_cv_text, stem, text_has_term
from wera_agent.export.cv_yaml import _skill_items
from wera_agent.nodes.ats import build_ats, reconcile_skills
from wera_agent.schemas.cv import Bullet, Language, MasterCV, Person, Role, Skill, Summary
from wera_agent.schemas.jobs import JobKeyword
from wera_agent.schemas.llm_outputs import REQUIRED_SHARE, KeywordList, ParsedCv
from wera_agent.schemas.pack import Cited, CvItem, CvSection, GuardResult, TailoredCV
from wera_agent.services.demo_data import seed_to_job
from wera_agent.services.store import CV_IMPORTED_KEY, Store, get_kv

# The live master CV v13's skills, as the 29 Nov import stored them.
V13_SKILLS = [
    "Corporate Due Diligence", "Companies House", "Filings", "Completion Management", "Legal Research (Lexis+",
    "Westlaw UK", "Practical Law)", "Virtual Data Rooms (HighQ", "Intralinks)", "Excel", "PowerPoint)",
    "iManage DMS", "English (Native)", "French (Conversational)",
]  # fmt: skip
REPAIRED = [
    "Corporate Due Diligence", "Companies House", "Filings", "Completion Management",
    "Legal Research (Lexis+, Westlaw UK, Practical Law)", "Virtual Data Rooms (HighQ, Intralinks)", "Excel",
    "PowerPoint", "iManage DMS",
]  # fmt: skip


def law_cv(skills: list[str] | None = None, version: int = 13) -> MasterCV:
    """A corporate trainee's CV, in the shape of the live law CV."""
    bullets = [
        "Drafted share purchase agreements and ancillary legal documents for three private M&A deals.",
        "Ran AML and KYC checks on new corporate clients before engagement.",
        "Prepared and submitted Companies House filings, tracking deadlines for 40 entities.",
        "Managed data protection queries from clients. Attended court hearings to take notes.",
    ]
    return MasterCV(
        version=version,
        person=Person(name="Amara Okafor", headline="Corporate trainee solicitor", location="London, UK", links=[]),
        summary=Summary(id="sum-01", text="Trainee in a corporate seat, focused on private M&A and due diligence."),
        experience=[
            Role(
                id="exp-blake",
                title="Trainee Solicitor",
                org="Blake Morgan LLP",
                start="2024-09",
                end="present",
                bullets=[Bullet(id=f"exp-blake-{n:02d}", text=t, tags=[]) for n, t in enumerate(bullets, start=1)],
            )
        ],
        projects=[],
        education=[],
        skills=[Skill(name=n, level="proficient") for n in (skills if skills is not None else REPAIRED)],
        languages=[],
    )


class TestStems:
    @pytest.mark.parametrize(
        "forms",
        [
            ("draft", "drafted", "drafting", "drafts"),
            ("document", "documents", "documentation"),
            ("prepare", "prepared", "preparing", "preparation"),
            ("file", "files", "filed", "filing", "filings"),
            ("comply", "complied", "compliance"),
            ("check", "checks", "checked"),
        ],
    )
    def test_a_words_forms_share_a_stem(self, forms):
        assert len({stem(w) for w in forms}) == 1, {w: stem(w) for w in forms}

    def test_a_double_s_is_not_a_plural(self):
        assert stem("process") == "process" and stem("business") == "business"


class TestBackingByMeaning:
    """`backs_term`: literal, or every content word of the term inside one line of the CV."""

    master = master_cv_text(law_cv())

    def test_a_verb_phrase_is_backed_by_the_line_that_does_it(self):
        assert not text_has_term(self.master, "draft legal documents")  # what a parser reads
        assert backs_term(self.master, "draft legal documents")

    def test_a_synonym_group_inside_a_term_counts_as_one_part(self):
        """ "anti-money laundering" is AML (`vocab.SYNONYMS`), and "checks" is the rest."""
        assert backs_term(self.master, "anti-money laundering checks")
        assert backs_term(self.master, "AML checks")
        assert backs_term(self.master, "know your customer")

    def test_aml_only_counts_as_the_acronym(self):
        assert not text_has_term("saved as notes.aml", "anti-money laundering")

    def test_generic_verbs_are_dropped(self):
        """ "Maintain" and "ensure" carry no requirement; the filings line holds the rest."""
        assert backs_term(self.master, "ensure Companies House filings")
        assert backs_term(self.master, "maintain filings")

    def test_an_unrelated_term_stays_unbacked(self):
        """The guard: "court" and "protection" are both on this CV, never in one claim."""
        assert not backs_term(self.master, "Court of Protection")
        assert not backs_term(self.master, "audio typing")
        assert not backs_term(self.master, "conveyancing")

    def test_words_spread_over_two_lines_back_nothing(self):
        assert not backs_term("Drafted letters to clients.\nReviewed legal opinions.", "draft legal documents")
        assert not backs_term("Drafted letters. Kept legal documents in order.", "draft legal documents")

    def test_a_term_with_nothing_but_generic_words_needs_the_literal(self):
        assert not backs_term("Strong work ethic, good experience.", "relevant experience")
        assert backs_term("Relevant experience in a law firm", "relevant experience")


class TestThePackPlacesTheTermLiterally:
    """Backed by meaning lifts `in_master_cv`; the skills line then carries the post's words, so
    `matched` becomes true the only way it can — literally."""

    KEYWORDS = [
        JobKeyword(term="draft legal documents", weight="required"),
        JobKeyword(term="Court of Protection", weight="required"),
        JobKeyword(term="Westlaw", weight="nice"),
    ]

    @pytest.fixture
    def setup(self, demo_jobs):
        cv = law_cv()
        job, evidence, _ = seed_to_job(demo_jobs["shortlist"][0], 0)
        evidence = evidence.model_copy(update={"keywords": self.KEYWORDS})
        doc = TailoredCV(
            job_id=job.id,
            cv_version=cv.version,
            summary=Cited(text=cv.summary.text, source_ids=["sum-01"]),
            sections=[
                CvSection(
                    kind="experience",
                    items=[
                        CvItem(
                            role_id="exp-blake",
                            bullets=[Cited(text=b.text, source_ids=[b.id]) for b in cv.experience[0].bullets[:2]],
                        )
                    ],
                )
            ],
            skills=[],
            omitted_bullet_ids=[],
            guard=GuardResult(pass_=True, violations=[], repaired=False),
        )
        return cv, job, evidence, doc

    def test_backed_by_meaning_is_in_master_cv_and_not_yet_matched(self, setup):
        cv, job, evidence, doc = setup
        report = build_ats(doc, cv=cv, evidence=evidence, cv_pages=2, job=job)
        by = {k.term: k for k in report.keywords}
        assert by["draft legal documents"].in_master_cv and not by["draft legal documents"].matched
        assert not by["Court of Protection"].in_master_cv
        assert report.coverage == 0 and report.best_score > report.score
        assert report.cv_version == cv.version

    def test_reconcile_writes_the_posts_words_and_only_for_what_the_cv_backs(self, setup):
        cv, job, evidence, doc = setup
        doc = reconcile_skills(doc, cv=cv, evidence=evidence, cv_pages=2, threshold=1.0)
        assert "draft legal documents" in doc.skills
        assert "Legal Research (Lexis+, Westlaw UK, Practical Law)" in doc.skills  # the tool, by its skill
        assert not any("court" in s.casefold() for s in doc.skills)
        report = build_ats(doc, cv=cv, evidence=evidence, cv_pages=2, job=job)
        by = {k.term: k for k in report.keywords}
        assert by["draft legal documents"].matched and by["Westlaw"].matched
        assert not by["Court of Protection"].matched and not by["Court of Protection"].in_master_cv
        # 2 + 1 of 2 + 2 + 1: the honest ceiling, with the Court of Protection still a gap.
        assert report.coverage == pytest.approx(3 / 5)

    def test_a_skill_that_says_it_in_other_words_is_shown_as_the_cv_says_it(self, setup):
        """6 Dec: it was "drafting contracts (Contract Drafting)". The CV's own skill now stands
        alone, and the report credits the post's term to it, so the score doesn't drop."""
        cv, job, evidence, doc = setup
        cv = cv.model_copy(update={"skills": [Skill(name="Contract Drafting", level="proficient")]})
        evidence = evidence.model_copy(update={"keywords": [JobKeyword(term="drafting contracts", weight="required")]})
        doc = reconcile_skills(doc, cv=cv, evidence=evidence, cv_pages=2, threshold=1.0)
        assert doc.skills == ["Contract Drafting"]
        assert build_ats(doc, cv=cv, evidence=evidence, cv_pages=2, job=job).keywords[0].matched


class TestSkillsRepair:
    def test_the_v13_list(self):
        fixed = repair_skills(law_cv(V13_SKILLS))
        assert [s.name for s in fixed.skills] == REPAIRED
        assert [(x.name, x.level) for x in fixed.languages] == [("English", "Native"), ("French", "Conversational")]
        assert all(s.level == "proficient" for s in fixed.skills)

    def test_a_language_already_listed_is_not_added_twice(self):
        cv = law_cv(["English (Native)", "Excel"]).model_copy(update={"languages": [Language(name="English", level="Native")]})
        fixed = repair_skills(cv)
        assert [s.name for s in fixed.skills] == ["Excel"] and len(fixed.languages) == 1

    def test_a_list_read_whole_is_left_alone(self):
        cv = law_cv(REPAIRED)
        assert repair_skills(cv).skills == cv.skills

    def test_a_bracket_that_never_closes_keeps_the_names_apart(self):
        assert [s.name for s in repair_skills(law_cv(["Excel (advanced", "Word"])).skills] == ["Excel", "Word"]

    def test_the_tools_stay_matchable_on_the_one_skill(self):
        """Kept in the name, not `aliases`: the export prints names, and a parser reads each tool."""
        line = "Legal Research (Lexis+, Westlaw UK, Practical Law)"
        for tool in ("Lexis+", "Westlaw UK", "Practical Law", "Legal Research"):
            assert text_has_term(line, tool), tool

    def test_an_import_is_repaired_on_the_way_in(self):
        parsed = ParsedCv(
            name="Amara Okafor", location="London", links=[], experience=[], projects=[], education=[],
            skills=V13_SKILLS, languages=[],
        )  # fmt: skip
        cv = to_master_cv(parsed, version=0)
        assert [s.name for s in cv.skills] == REPAIRED and [x.name for x in cv.languages] == ["English", "French"]

    def test_the_cv_file_reads_a_bracketed_skill_back_whole(self):
        assert _skill_items("Legal Research (Lexis+, Westlaw UK, Practical Law) · Excel, iManage DMS") == [
            "Legal Research (Lexis+, Westlaw UK, Practical Law)",
            "Excel",
            "iManage DMS",
        ]


class TestRepairCli:
    def _put_v13(self) -> int:
        with transaction() as session:
            store = Store(session)
            cv = store.cv()
            broken = cv.model_copy(update={"skills": [Skill(name=n, level="proficient") for n in V13_SKILLS], "languages": []})
            return store.put_cv(broken, rescore=False)

    def test_dry_run_saves_nothing(self, client, capsys):
        from wera_agent.cli import main

        version = self._put_v13()
        assert main(["cv", "repair-skills", "--account", "local", "--dry-run"]) == 0
        out = capsys.readouterr().out
        assert "Legal Research (Lexis+, Westlaw UK, Practical Law)" in out and "Dry run" in out
        with transaction() as session:
            assert Store(session).cv().version == version

    def test_saves_a_new_version_as_an_edit(self, client, capsys):
        from wera_agent.cli import main

        version = self._put_v13()
        with transaction() as session:
            stamp = get_kv(session, CV_IMPORTED_KEY)
        assert main(["cv", "repair-skills", "--account", "local"]) == 0
        with transaction() as session:
            cv = Store(session).cv()
            assert cv.version == version + 1
            assert [s.name for s in cv.skills] == REPAIRED
            assert ("English", "Native") in [(x.name, x.level) for x in cv.languages]
            assert get_kv(session, CV_IMPORTED_KEY) == stamp  # an edit, not an import
            assert owned(session, MasterCvRow, version) is not None  # the old version stays
        # Run again: nothing left to repair, nothing saved.
        assert main(["cv", "repair-skills", "--account", "local"]) == 0
        assert "Nothing to repair" in capsys.readouterr().out
        with transaction() as session:
            assert Store(session).cv().version == version + 1


class TestRequiredShare:
    def _keywords(self, n: int, soft: int = 0) -> list[dict]:
        hard = [{"term": f"Term {i}", "weight": "required", "category": "hard_skill"} for i in range(n)]
        return hard + [{"term": f"Trait {i}", "weight": "required", "category": "soft_skill"} for i in range(soft)]

    def test_all_required_is_capped_in_the_posts_order(self):
        out = KeywordList.model_validate({"keywords": self._keywords(10)}).keywords
        assert [k.weight for k in out] == ["required"] * 6 + ["nice"] * 4
        assert REQUIRED_SHARE == 0.6

    def test_soft_skills_take_no_share_and_are_left_alone(self):
        out = KeywordList.model_validate({"keywords": self._keywords(5, soft=3)}).keywords
        assert [k.weight for k in out if k.category != "soft_skill"] == ["required"] * 3 + ["nice"] * 2
        assert all(k.weight == "required" for k in out if k.category == "soft_skill")

    def test_one_term_may_be_required(self):
        assert KeywordList.model_validate({"keywords": self._keywords(1)}).keywords[0].weight == "required"

    def test_a_list_under_the_share_is_unchanged(self):
        data = [
            {"term": "Excel", "weight": "required", "category": "tool"},
            {"term": "Xero", "weight": "nice", "category": "tool"},
            {"term": "VAT returns", "weight": "nice", "category": "hard_skill"},
        ]
        out = KeywordList.model_validate({"keywords": data}).keywords
        assert [k.weight for k in out] == ["required", "nice", "nice"]


def _ready(api) -> dict:
    return next(a for a in api.ok("GET", "/applications")["items"] if a["status"] == "ready_for_review")


def _ats_versions(app_id: str) -> int:
    with transaction() as session:
        return session.scalar(
            select(func.count()).select_from(DocumentRow).where(DocumentRow.application_id == app_id, DocumentRow.kind == "ats")
        )


class TestRecheck:
    def test_measures_against_the_current_cv_and_keeps_a_version(self, api):
        app = _ready(api)
        drafted_for = api.ok("GET", f"/applications/{app['id']}")["pack"]["cv"]["cvVersion"]
        with transaction() as session:
            store = Store(session)
            new_version = store.put_cv(store.cv().model_copy(), rescore=False)
        before = _ats_versions(app["id"])
        report = api.ok("POST", f"/applications/{app['id']}/ats/recheck")
        assert report["cvVersion"] == new_version > drafted_for
        pack = api.ok("GET", f"/applications/{app['id']}")["pack"]
        assert pack["ats"]["cvVersion"] == new_version
        assert pack["cv"]["cvVersion"] == drafted_for  # the CV itself isn't redrafted
        assert _ats_versions(app["id"]) == before + 1

    def test_backing_follows_the_cv_it_is_measured_against(self, api):
        """A keyword the old CV didn't back is backed once the current CV says it — `matched` doesn't move."""
        app = _ready(api)
        old = api.ok("GET", f"/applications/{app['id']}")["pack"]["ats"]
        gap = next((k for k in old["keywords"] if not k["inMasterCv"]), None)
        if gap is None:
            pytest.skip("the demo pack backs every keyword")
        with transaction() as session:
            store = Store(session)
            cv = store.cv()
            store.put_cv(cv.model_copy(update={"skills": [*cv.skills, Skill(name=gap["term"], level="familiar")]}), rescore=False)
        report = api.ok("POST", f"/applications/{app['id']}/ats/recheck")
        now = next(k for k in report["keywords"] if k["term"] == gap["term"])
        assert now["inMasterCv"] and now["matched"] == gap["matched"]

    def test_an_unknown_application(self, api):
        assert api.code("POST", "/applications/nope/ats/recheck") == "NOT_FOUND"


class TestNotMeasured:
    def test_a_report_with_no_keywords_says_why_in_the_list(self, store):
        app_id = next(a.id for a in store.list_applications() if a.status == "ready_for_review")
        assert next(a for a in store.list_applications() if a.id == app_id).coverage_unmeasured is None
        pack = store._load_pack(app_id)
        evidence = store._evidence(store._app_row(app_id).job_id).model_copy(update={"keywords": []})
        pack.ats = build_ats(
            pack.cv, cv=store.cv(), evidence=evidence, cv_pages=1, job=store._job(store._job_row(store._app_row(app_id).job_id))
        )
        store._save_pack(app_id, pack, ("ats",))
        item = next(a for a in store.list_applications() if a.id == app_id)
        assert item.coverage == 0 and item.coverage_unmeasured == "Not measured: the post names no keywords."

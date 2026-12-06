"""4 Dec (M10): ATS that understands capabilities, not just vendor names.

An agentic-AI post — "deploy … AI platforms such as Anthropic, OpenAI, Microsoft, Google,
Salesforce, SAP and Palantir … agentic solutions … RAG … microservices" — came back as the seven
vendor names and nothing else, and the review panel read 0% (6 keywords, 6 "need new experience")
to an applicant who builds on Claude. Held here:

1. `keywords.extract`'s output: a vendor-only list is refused with a reason to group it; a grouped
   term keeps only the alternatives the post names (`KeywordList`).
2. Backing through an alternative or an equivalent (`vocab.backed_by`, `vocab.EQUIVALENTS`), never
   `matched`, which stays literal.
3. `any_of` carried through the fit evidence, the ATS report and the side-by-side view.
4. `EXTRACT_VERSION`: keywords read before this are read again on the next score.
"""

import pytest
from pydantic import ValidationError

from wera_agent.db.models import FitReportRow
from wera_agent.db.session import owned, transaction
from wera_agent.domain import vocab
from wera_agent.domain.vocab import backed_by, equivalence_classes, in_post, listed_names, text_has_ask
from wera_agent.llm.demo import respond
from wera_agent.nodes import fit
from wera_agent.nodes.ats import build_ats, compare, reconcile_skills
from wera_agent.schemas.cv import Bullet, MasterCV, Person, Role, Skill, Summary
from wera_agent.schemas.jobs import JobKeyword
from wera_agent.schemas.llm_outputs import KeywordList
from wera_agent.schemas.pack import AtsKeyword, Cited, CvItem, CvSection, GuardResult, TailoredCV
from wera_agent.services.demo_data import seed_to_job
from wera_agent.services.store import Store
from wera_agent.sources.normalise import from_pasted

# The screenshot's post, as the applicant saw it.
POST = (
    "We help clients deploy, scale and operationalise AI platforms such as Anthropic, OpenAI, Microsoft, "
    "Google, Salesforce, SAP and Palantir to deliver real outcomes.\n\n"
    "What you'll bring:\n"
    "- Experience designing and deploying agentic solutions, covering agents, orchestration, context "
    "engineering, RAG and workflows.\n"
    "- Experience with cloud-native systems, including APIs, microservices, containerisation and serverless.\n"
    "- An interest in agentic AI."
)
VENDORS = ["Anthropic", "OpenAI", "Microsoft", "Google", "Salesforce", "SAP", "Palantir"]
CLAUDE_LINE = "Built agentic workflows on Claude with RAG over company documents."


def kw(term: str, weight: str = "required", category: str = "hard_skill", any_of: list[str] | None = None) -> dict:
    return {"term": term, "weight": weight, "category": category, "any_of": any_of or []}


def extract(keywords: list[dict], post: str = POST) -> KeywordList:
    return KeywordList.model_validate({"keywords": keywords}, context={"post": post})


class TestExtractionValidators:
    def test_the_screenshots_vendor_only_list_is_refused_with_a_reason_to_group_it(self):
        with pytest.raises(ValidationError) as caught:
            extract([kw(v, category="tool") for v in VENDORS[:6]])
        message = str(caught.value)
        assert "vendor_list" in message or "names from one list" in message
        assert "any_of" in message and "ONE term" in message

    def test_a_grouped_term_with_its_members_in_the_post_passes(self):
        out = extract(
            [
                kw("agentic AI"),
                kw("RAG"),
                kw("orchestration"),
                kw("microservices", "nice"),
                kw("AI platforms", category="tool", any_of=VENDORS),
            ]
        )
        grouped = next(k for k in out.keywords if k.any_of)
        assert grouped.term == "AI platforms" and grouped.any_of == VENDORS

    def test_a_label_the_post_doesnt_use_stands_on_its_members(self):
        out = extract([kw("agentic AI"), kw("LLM platforms", category="tool", any_of=["Anthropic", "OpenAI"])])
        assert [k.term for k in out.keywords] == ["agentic AI", "LLM platforms"]

    def test_members_the_post_doesnt_name_are_dropped(self):
        out = extract([kw("RAG"), kw("LLM platforms", category="tool", any_of=["Anthropic", "Cohere", "Mistral"])])
        assert next(k for k in out.keywords if k.term == "LLM platforms").any_of == ["Anthropic"]

    def test_a_group_with_no_member_in_the_post_and_an_invented_label_is_dropped(self):
        out = extract([kw("RAG"), kw("LLM platforms", category="tool", any_of=["Cohere", "Mistral"])])
        assert [k.term for k in out.keywords] == ["RAG"]

    def test_a_term_already_in_a_group_is_counted_once_as_the_group(self):
        out = extract([kw("RAG"), kw("AI platforms", category="tool", any_of=VENDORS), kw("OpenAI", "nice", "tool")])
        assert [k.term for k in out.keywords] == ["RAG", "AI platforms"]

    def test_a_few_names_among_many_capabilities_pass(self):
        """A model that lists two vendors as well as the capabilities isn't refused: the rule is
        for a list that crowds out everything else."""
        out = extract(
            [kw(t) for t in ("agentic AI", "RAG", "orchestration", "microservices", "serverless")]
            + [kw("Anthropic"), kw("OpenAI")]
        )
        assert len(out.keywords) == 7

    def test_a_tech_stack_without_such_as_is_not_a_vendor_list(self):
        post = "You will build services with Python, Django, Kafka and Kubernetes."
        out = extract([kw("Python"), kw("Django"), kw("Kafka"), kw("Kubernetes")], post=post)
        assert len(out.keywords) == 4

    def test_required_share_still_holds_with_a_grouped_term(self):
        out = extract([kw("agentic AI"), kw("RAG"), kw("orchestration"), kw("AI platforms", category="tool", any_of=VENDORS)])
        assert sum(k.weight == "required" for k in out.keywords) == 2  # floor(4 x 0.6)

    def test_a_list_ends_at_its_line(self):
        """Golden ad 19: "including LangGraph-based multi-step runs" is one bullet; the Python,
        FastAPI and PostgreSQL in the bullets below it are not in its list."""
        post = (
            "- Maintain the agent scaffolding, including LangGraph-based multi-step runs\n"
            "- FastAPI services and PostgreSQL for experiment tracking\n"
            "- Strong Python; you write code other people can run"
        )
        assert listed_names(post, ["Python", "FastAPI", "PostgreSQL", "LangGraph"]) == []

    def test_listed_names_finds_the_example_list(self):
        assert listed_names(POST, VENDORS) == VENDORS
        assert listed_names(POST, ["APIs", "microservices", "containerisation", "serverless"]) == []


class TestEquivalences:
    def test_a_claude_cv_backs_llm_platforms_through_the_class(self):
        assert backed_by("LLM platforms", ["Anthropic", "OpenAI"], CLAUDE_LINE) == "Claude"

    def test_a_claude_cv_backs_a_bare_openai(self):
        assert backed_by("OpenAI", [], CLAUDE_LINE) == "Claude"

    def test_salesforce_alone_stays_unbacked_by_a_claude_cv(self):
        assert backed_by("Salesforce", [], CLAUDE_LINE) is None

    def test_a_bare_vendor_in_a_list_needs_the_cv_to_name_it(self):
        assert backed_by("AI platforms", ["Microsoft", "Google"], "Built dashboards in Tableau.") is None
        assert backed_by("AI platforms", ["Microsoft", "Google"], "Built search tooling at Google.") == "Google"

    def test_agentic_solutions_is_backed_by_agentic_workflows(self):
        assert backed_by("agentic solutions", [], CLAUDE_LINE) == "agentic solutions"
        assert vocab.text_has_term(CLAUDE_LINE, "agentic AI")

    def test_unrelated_terms_stay_unbacked(self):
        for term in ("Kubernetes", "Salesforce", "SAP", "serverless", "context engineering"):
            assert backed_by(term, [], CLAUDE_LINE) is None, term

    def test_capabilities_have_their_spellings(self):
        assert vocab.text_has_term("Orchestrating LLM calls across tools", "orchestration")
        assert vocab.text_has_term("Moved services to a cloud native stack", "cloud-native")
        assert vocab.text_has_term("Shipped containerization for the API", "containerisation")

    def test_lower_case_words_are_not_products(self):
        assert backed_by("LLM platforms", [], "Ideas must cohere; a llama and a mistral wind.") is None

    def test_classes_follow_member_synonyms_not_wide_groups(self):
        assert equivalence_classes("Postgres") == ["sql_databases"]
        assert equivalence_classes("SQL") == []
        assert equivalence_classes("LLM platforms experience") == ["llm_providers"]
        assert backed_by("cloud providers", [], "Deployed on Amazon Web Services.") == "AWS"

    def test_matched_stays_literal(self):
        assert text_has_ask("Shipped on Anthropic's API", "LLM platforms", ["Anthropic", "OpenAI"])
        assert not text_has_ask(CLAUDE_LINE, "LLM platforms", ["Anthropic", "OpenAI"])

    def test_in_post_keeps_a_group_by_its_members(self):
        stored = [JobKeyword(term="LLM platforms", weight="required", any_of=["Anthropic", "Cohere"])]
        assert [(k.term, k.any_of) for k in in_post(stored, POST)] == [("LLM platforms", ["Anthropic"])]


def claude_cv() -> MasterCV:
    bullets = [CLAUDE_LINE, "Designed REST APIs and microservices for a payments platform."]
    return MasterCV(
        version=3,
        person=Person(name="Sam Rivera", headline="AI engineer", location="London, UK", links=[]),
        summary=Summary(id="sum-01", text="Engineer building LLM products."),
        experience=[
            Role(
                id="exp-acme",
                title="AI Engineer",
                org="Acme",
                start="2023-01",
                end="present",
                bullets=[Bullet(id=f"exp-acme-{n:02d}", text=t, tags=[]) for n, t in enumerate(bullets, start=1)],
            )
        ],
        projects=[],
        education=[],
        skills=[Skill(name=n, level="proficient") for n in ("Python", "Claude", "RAG")],
        languages=[],
    )


KEYWORDS = [
    JobKeyword(term="agentic AI", weight="required", category="hard_skill"),
    JobKeyword(term="LLM platforms", weight="required", category="tool", any_of=["Anthropic", "OpenAI"]),
    JobKeyword(term="Salesforce", weight="nice", category="tool"),
    JobKeyword(term="serverless", weight="nice", category="hard_skill"),
]


@pytest.fixture
def setup(demo_jobs):
    cv = claude_cv()
    job, evidence, _ = seed_to_job(demo_jobs["shortlist"][0], 0)
    job = job.model_copy(update={"description_md": POST})
    evidence = evidence.model_copy(update={"keywords": KEYWORDS})
    doc = TailoredCV(
        job_id=job.id,
        cv_version=cv.version,
        summary=Cited(text=cv.summary.text, source_ids=["sum-01"]),
        sections=[
            CvSection(
                kind="experience",
                items=[
                    CvItem(role_id="exp-acme", bullets=[Cited(text=cv.experience[0].bullets[1].text, source_ids=["exp-acme-02"])])
                ],
            )
        ],
        skills=[],
        omitted_bullet_ids=[],
        guard=GuardResult(pass_=True, violations=[], repaired=False),
    )
    return cv, job, evidence, doc


class TestAtsReport:
    def test_a_grouped_ask_is_backed_via_the_cvs_own_word(self, setup):
        cv, job, evidence, doc = setup
        report = build_ats(doc, cv=cv, evidence=evidence, cv_pages=2, job=job)
        by = {k.term: k for k in report.keywords}
        platforms = by["LLM platforms"]
        assert platforms.in_master_cv and not platforms.matched
        assert platforms.backed_by == "Claude" and platforms.any_of == ["Anthropic", "OpenAI"]
        assert by["agentic AI"].in_master_cv and by["agentic AI"].backed_by is None
        assert not by["Salesforce"].in_master_cv and by["Salesforce"].backed_by is None
        assert not by["serverless"].in_master_cv
        # Backed through a listed skill, so it is not a new skill to suggest.
        assert "LLM platforms" not in report.suggested_skills

    def test_the_skills_line_uses_the_cvs_word_never_a_vendor_it_doesnt_name(self, setup):
        cv, job, evidence, doc = setup
        doc = reconcile_skills(doc, cv=cv, evidence=evidence, cv_pages=2, threshold=1.0)
        # 6 Dec: the CV's own skill alone; it was "LLM platforms (Claude)". Still matched below.
        assert "Claude" in doc.skills and not any("(" in s for s in doc.skills)
        line = " ".join(doc.skills)
        for vendor in ("Anthropic", "OpenAI", "Salesforce"):
            assert vendor not in line
        report = build_ats(doc, cv=cv, evidence=evidence, cv_pages=2, job=job)
        assert {k.term: k for k in report.keywords}["LLM platforms"].matched

    def test_a_product_term_is_not_respelled_onto_the_cv(self, setup):
        cv, job, evidence, doc = setup
        evidence = evidence.model_copy(update={"keywords": [JobKeyword(term="OpenAI", weight="required", category="tool")]})
        doc = reconcile_skills(doc, cv=cv, evidence=evidence, cv_pages=2, threshold=1.0)
        assert not any("OpenAI" in s for s in doc.skills)

    def test_a_tailored_cv_naming_a_member_matches_the_group(self, setup):
        cv, job, evidence, doc = setup
        doc = doc.model_copy(update={"skills": ["Anthropic API"]})
        report = build_ats(doc, cv=cv, evidence=evidence, cv_pages=2, job=job)
        assert {k.term: k for k in report.keywords}["LLM platforms"].matched


class TestCompare:
    def test_statuses_with_backed_by(self, setup):
        cv, job, evidence, doc = setup
        report = build_ats(doc, cv=cv, evidence=evidence, cv_pages=2, job=job)
        cv_text = "Designed REST APIs and microservices.\nSkills: Python · Anthropic"
        view = compare(job, report.keywords, cv_text, master=vocab.master_cv_text(cv))
        by = {k.term: k for k in view.keywords}
        assert by["LLM platforms"].status == "matched" and by["LLM platforms"].backed_by == "Anthropic"
        assert by["LLM platforms"].cv_spans and by["LLM platforms"].any_of == ["Anthropic", "OpenAI"]
        # The ad highlights the listed vendors for the grouped ask.
        assert {view.job_text[s.start : s.end] for s in by["LLM platforms"].job_spans} == {"Anthropic", "OpenAI"}
        assert by["agentic AI"].status == "in_cv" and by["agentic AI"].backed_by is None
        assert by["Salesforce"].status == "missing" and by["Salesforce"].backed_by is None
        assert by["serverless"].status == "missing"

    def test_in_cv_through_an_equivalent_says_which_word(self, setup):
        cv, job, evidence, doc = setup
        keywords = [
            AtsKeyword(term="LLM platforms", weight="required", matched=False, in_master_cv=False, any_of=["Anthropic", "OpenAI"])
        ]
        view = compare(job, keywords, "Designed REST APIs.", master=vocab.master_cv_text(cv))
        row = view.keywords[0]
        assert row.status == "in_cv" and row.backed_by == "Claude" and not row.cv_spans
        assert view.stale  # stored as unbacked; the matcher now backs it


class TestDemoAndFit:
    def test_the_demo_returns_the_grouped_shape_and_it_validates(self, demo_cv):
        raw = respond("keywords.extract", {"job": POST}, {"cv": demo_cv, "post": POST})
        out = KeywordList.model_validate(raw, context={"post": POST})
        grouped = [k for k in out.keywords if k.any_of]
        assert len(grouped) == 1 and grouped[0].term == "AI platforms" and grouped[0].any_of == VENDORS
        terms = {k.term for k in out.keywords}
        assert {"agentic AI", "RAG", "orchestration", "microservices"} <= terms
        assert not terms & set(VENDORS)

    def test_keywords_for_carries_any_of_to_the_job_keyword(self, client):
        with transaction() as session:
            cv = Store(session).cv()
            job = from_pasted(POST, title="AI Engineer", company="Northwind", location_raw=None, now=0)
            asks = fit.keywords_for(session, job, cv)
        grouped = [k for k in asks.keywords if k.any_of]
        assert grouped and grouped[0].any_of == VENDORS


class TestExtractVersion:
    def test_new_evidence_is_stamped_and_reused(self, client):
        with transaction() as session:
            store = Store(session)
            job = store._job(store._job_row("job-fernhill-mle"))
            fit.evidence_for(session, job, store.cv(), model="m10-test", now=0)
            row = owned(session, FitReportRow, job.id)
            assert row.evidence["extract"] == fit.EXTRACT_VERSION
            assert fit.known_keywords(session, job) is not None

    def test_keywords_from_before_the_version_are_read_again(self, client):
        with transaction() as session:
            store = Store(session)
            job = store._job(store._job_row("job-fernhill-mle"))
            fit.evidence_for(session, job, store.cv(), model="m10-test", now=0)
            row = owned(session, FitReportRow, job.id)
            row.evidence = {k: v for k, v in row.evidence.items() if k != "extract"}  # as stored before M10
            session.flush()
            assert fit.known_keywords(session, job) is None
            row.evidence = {**row.evidence, "extract": 1}
            session.flush()
            assert fit.known_keywords(session, job) is None

    def test_an_old_extraction_is_replaced_on_the_next_score(self, client, monkeypatch):
        calls: list[str] = []
        real = fit.keywords_for

        def counting(session, job, cv):
            calls.append(job.id)
            return real(session, job, cv)

        monkeypatch.setattr(fit, "keywords_for", counting)
        with transaction() as session:
            store = Store(session)
            job = store._job(store._job_row("job-fernhill-mle"))
            cv = store.cv()
            fit.evidence_for(session, job, cv, model="m10-test", now=0)
            row = owned(session, FitReportRow, job.id)
            row.evidence = {k: v for k, v in row.evidence.items() if k != "extract"}
            session.flush()
            calls.clear()
            # Another scoring model: the score is stale, and the old keywords are not reused.
            _, scored_now, _ = fit.evidence_for(session, job, cv, model="m10-other", now=0)
            assert scored_now and calls == [job.id]
            assert owned(session, FitReportRow, job.id).evidence["extract"] == fit.EXTRACT_VERSION


class TestRegenerateReadsKeywordsAgain:
    """4 Dec (M10): Regenerate drafts from a job's stored keywords, so a job scored before today's
    extraction is scored again first (`Store.refresh_keywords`) — once, then never again."""

    def test_old_keywords_are_read_again_once(self, store):
        from sqlalchemy import select

        from wera_agent.db.models import FitReportRow

        row = store.s.scalars(select(FitReportRow)).first()
        assert row is not None
        row.evidence = {k: v for k, v in row.evidence.items() if k != "extract"}  # read before version 2
        store.s.flush()
        assert store.refresh_keywords(row.job_id) is True
        assert fit.current_extract(store.s.get(FitReportRow, (row.user_id, row.job_id)).evidence)
        assert store.refresh_keywords(row.job_id) is False

    def test_a_job_with_no_score_has_nothing_to_refresh(self, store):
        assert store.refresh_keywords("job-that-does-not-exist") is False

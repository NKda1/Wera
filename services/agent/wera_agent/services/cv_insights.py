"""How the master CV performs (CV-11, 23 Nov): per line, per skill, and as a whole.

The master CV editor shows, beside each line, the writing checks the Writing card makes for a
pack (`domain.writing`: an action verb, a figure, and here the line's length too) and how many of
the recent jobs' keywords the line carries; beside each skill, how many recent jobs ask for it;
and above it all, how ready the CV is for an ATS in general. Arithmetic over rows WERA already
has — the fit reports' keywords (as Upskills reads them), the packs' ATS reports and `cv.profile`'s
cache — so it costs no model call and is as fresh as the last search.

**Which jobs count** is Upskills' rule (`services.upskills`): scored jobs first seen in the window,
not those hidden as not a posting or a duplicate, and not culture terms, degrees or what the
analyst labelled a trait. A line "carries" a keyword when its printed text shows it under any
spelling that counts (`vocab.text_has_term`, the ATS report's test); tags don't print, so they
don't count here.
"""

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import logfire
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import parse_ms
from ..db.models import FitReportRow, JobRow
from ..domain import degrees
from ..domain.vocab import group_key, not_a_skill, skill_text, text_has_term
from ..domain.writing import SKILLS_COUNT, SUMMARY_WORDS, _target, _words, bullet_length, check_bullet, writing_report
from ..errors import validation_fields
from ..export import cv_yaml
from ..schemas.cv import Contact, MasterCV
from ..schemas.cv_file import CvIssue
from ..schemas.cv_insights import (
    CvInsights,
    CvLineCheck,
    CvLineInsight,
    CvReadiness,
    CvSkillInsight,
    CvSkillSuggestion,
    MasterCvPreview,
)
from ..schemas.pack import WritingTarget
from ..schemas.upskills import UpskillsReport
from . import upskills

# The keywords shown beside a line, and the suggestions under the skills.
TERMS_SHOWN = 5
SUGGESTIONS = 8


def line_check(text: str, *, figure: str | None = None) -> CvLineCheck:
    """One line's writing checks: ATSC-09's verb and figure, and its length (`BULLET_WORDS`)."""
    issues, weak, suggestions, prompt = check_bullet(text, figure=figure)
    words, length = bullet_length(text)
    return CvLineCheck(
        issues=[*issues, *([length] if length else [])],  # type: ignore[list-item] — the literals above
        words=words,
        weak_phrase=weak,
        suggestions=suggestions,
        figure_prompt=prompt,
    )


def line_checks(cv: MasterCV, *, implied: Mapping[str, str] | None = None) -> dict[str, CvLineCheck]:
    """Every role and project line with text, by id. The summary is measured whole (its words,
    `WritingReport.summary`), not as a line: it isn't meant to open with a verb."""
    implied = implied or {}
    return {
        b.id: line_check(b.text, figure=implied.get(b.id))
        for r in [*cv.experience, *cv.projects]
        for b in r.bullets
        if b.text.strip()
    }


@dataclass
class Ask:
    """One keyword group the recent jobs ask for: its spellings, kinds, and the jobs asking."""

    spellings: Counter = field(default_factory=Counter)
    categories: Counter = field(default_factory=Counter)
    jobs: set[str] = field(default_factory=set)

    @property
    def term(self) -> str:
        return self.spellings.most_common(1)[0][0]

    @property
    def category(self) -> str | None:
        return self.categories.most_common(1)[0][0] if self.categories else None


def recent_asks(session: Session, cv: MasterCV, *, now: int, days: int = upskills.WINDOW_DAYS) -> tuple[int, dict[str, Ask]]:
    """The scored jobs in the window, and what they ask for by keyword group (Upskills' rule)."""
    since = now - days * upskills.DAY_MS
    traits = {key for key, note in upskills.notes_for(session, cv.version).items() if note.kind == "trait"}
    asks: dict[str, Ask] = defaultdict(Ask)
    considered = 0
    for evidence, job in session.execute(select(FitReportRow.evidence, JobRow).join(JobRow, JobRow.id == FitReportRow.job_id)):
        if str(job.data.get("hiddenReason") or "").startswith(("Not a job posting", "Duplicate")):
            continue
        if not job.first_seen or parse_ms(job.first_seen) < since:
            continue
        considered += 1
        for k in (evidence or {}).get("keywords") or []:
            term = str(k.get("term") or "").strip()
            if not term or not_a_skill(term) or degrees.looks_like_degree(term):
                continue
            key = group_key(term)
            if key in traits:
                continue
            ask = asks[key]
            ask.spellings[term] += 1
            if k.get("category"):
                ask.categories[k["category"]] += 1
            ask.jobs.add(job.id)
    return considered, dict(asks)


def _carried(text: str, asks: dict[str, Ask]) -> list[Ask]:
    """The keyword groups a text shows, most-asked first."""
    found = [a for a in asks.values() if any(text_has_term(text, t) for t in a.spellings)]
    return sorted(found, key=lambda a: (-len(a.jobs), a.term.lower()))


def build(
    session: Session,
    cv: MasterCV,
    *,
    now: int,
    report: UpskillsReport,
    implied: Mapping[str, str] | None = None,
    ats_scores: list[float] | None = None,
    rescore_jobs: int = 0,
    score_allowance: int | None = None,
) -> CvInsights:
    """The insights for the saved CV. `report` is Upskills' (quick wins and coverage), `implied`
    `cv.profile`'s implied results by line id, `ats_scores` the drafted packs' ATS scores."""
    considered, asks = recent_asks(session, cv, now=now, days=report.window_days)

    lines: dict[str, CvLineInsight] = {}
    for line_id, check in line_checks(cv, implied=implied).items():
        text = next(b.text for r in [*cv.experience, *cv.projects] for b in r.bullets if b.id == line_id)
        carried = _carried(text, asks)
        jobs = set().union(*(a.jobs for a in carried)) if carried else set()
        lines[line_id] = CvLineInsight(**check.model_dump(), jobs=len(jobs), terms=[a.term for a in carried[:TERMS_SHOWN]])
    if cv.summary and cv.summary.text.strip():
        carried = _carried(cv.summary.text, asks)
        jobs = set().union(*(a.jobs for a in carried)) if carried else set()
        words, _ = bullet_length(cv.summary.text)
        lines[cv.summary.id] = CvLineInsight(
            issues=[], words=words, jobs=len(jobs), terms=[a.term for a in carried[:TERMS_SHOWN]]
        )

    skills: list[CvSkillInsight] = []
    for skill in cv.skills:
        said = skill_text(skill)
        matched = [a for a in asks.values() if any(text_has_term(said, t) for t in a.spellings)]
        jobs = set().union(*(a.jobs for a in matched)) if matched else set()
        kinds: Counter = Counter()
        for a in matched:
            if a.category:
                kinds[a.category] += len(a.jobs)
        skills.append(
            CvSkillInsight(name=skill.name, jobs=len(jobs), category=kinds.most_common(1)[0][0] if kinds else None)  # type: ignore[arg-type]
        )

    listed = {s.name.strip().lower() for s in cv.skills} | {a.strip().lower() for s in cv.skills for a in s.aliases or []}
    suggestions = [
        CvSkillSuggestion(term=w.term, category=w.category, jobs=w.jobs, line=w.line, evidence=w.evidence)
        for w in report.quick_wins
        if w.term.strip().lower() not in listed
    ][:SUGGESTIONS]

    c = report.coverage
    asked = c.covered + c.quick_wins + c.missing
    writing = writing_report(cv_yaml.general(cv), cv, implied=implied)
    scores = ats_scores or []
    return CvInsights(
        cv_version=cv.version,
        readiness=CvReadiness(
            jobs=considered,
            window_days=report.window_days,
            listed_share=round(c.covered / asked, 3) if asked else 0.0,
            shown_share=round((c.covered + c.quick_wins) / asked, 3) if asked else 0.0,
            action_share=round(writing.action_share, 3),
            number_share=round(writing.number_share, 3),
            lines=writing.bullet_count,
            summary=summary_target(cv),
            skills=skills_target(len(writing_skills(cv))),
            ats_average=round(sum(scores) / len(scores), 1) if scores else None,
            packs=len(scores),
        ),
        lines=lines,
        skills=skills,
        suggestions=suggestions,
        skills_limit=SKILLS_COUNT[1],
        rescore_jobs=rescore_jobs,
        score_allowance=score_allowance,
    )


def writing_skills(cv: MasterCV) -> list[str]:
    return [s.name for s in cv.skills if s.name.strip()]


def summary_target(cv: MasterCV) -> WritingTarget:
    return _target(
        _words(cv.summary.text if cv.summary else ""),
        SUMMARY_WORDS,
        "words in the summary",
        low_hint="Say what you do, for whom, and one result.",
        high_hint="Keep the two or three points most of your jobs ask about.",
    )


def skills_target(count: int) -> WritingTarget:
    """The skills list against ATSC-09's 8–15. The master list may hold more than 15: each
    tailored CV lists up to 15, the ones its job asks for, so more is choice, not a fault."""
    low, high = SKILLS_COUNT
    if count < low:
        message = f"{count} skills; aim for {low} at least. Add skills your CV's lines already show."
    elif count > high:
        message = f"{count} skills. Each tailored CV lists up to {high}, the ones its job asks for."
    else:
        message = f"{count} skills, inside the {low}–{high} a tailored CV lists"
    return WritingTarget(count=count, low=low, high=high, ok=count >= low, message=message)


def _previewable(raw: dict[str, Any]) -> dict[str, Any]:
    """The editor's CV with what is half-added left out: a skill, link or language with nothing
    typed in it yet. Everything else is validated as a save would be."""
    out = dict(raw)
    if isinstance(out.get("skills"), list):
        out["skills"] = [s for s in out["skills"] if not isinstance(s, dict) or str(s.get("name") or "").strip()]
    if isinstance(out.get("languages"), list):
        out["languages"] = [x for x in out["languages"] if not isinstance(x, dict) or str(x.get("name") or "").strip()]
    person = out.get("person")
    if isinstance(person, dict) and isinstance(person.get("links"), list):
        out["person"] = {
            **person,
            "links": [x for x in person["links"] if not isinstance(x, dict) or str(x.get("url") or "").strip()],
        }
    return out


def preview(
    raw: dict[str, Any], *, contact: Contact, on: datetime, implied: Mapping[str, str] | None = None, pages: bool = True
) -> MasterCvPreview:
    """CV-10: the master CV in the editor, saved or not, as the pages it prints — the general CV
    (`cv_yaml.general`) in the default design, through the same RenderCV path as a pack's CV
    file — with each line's writing checks. Saves nothing and calls no model. A CV that doesn't
    validate or render comes back as issues, not an error: the editor asks while the person types."""
    from ..export import cv_pdf

    try:
        cv = MasterCV.model_validate(_previewable(raw))
    except ValidationError as err:
        fields = validation_fields(list(err.errors()))
        return MasterCvPreview(pages=[], issues=[CvIssue(message=msg, where=where) for where, msg in fields.items()])
    out = MasterCvPreview(
        pages=[],
        issues=[],
        lines=line_checks(cv, implied=implied),
        summary=summary_target(cv),
        skills=skills_target(len(writing_skills(cv))),
    )
    if not pages:
        return out
    try:
        document, _ = cv_yaml.build(cv_yaml.general(cv), cv, design=cv_yaml.default_design(size=cv_yaml.master_page_size(cv)))
        out.pages = cv_pdf.preview(document, contact, on=on)
    except cv_yaml.CvFileInvalid as err:
        out.issues = err.issues
    except Exception as err:  # Typst can refuse what RenderCV accepted; the editor keeps its last pages
        logfire.warn("The master CV preview didn't render: {err}", err=str(err))
        first = (str(err).strip().splitlines() or [type(err).__name__])[0][:300]
        out.issues = [CvIssue(message=f"RenderCV couldn't typeset it: {first}")]
    return out


def ats_scores(session: Session) -> list[float]:
    """Each live pack's latest ATS score (0–100): packs not discarded, scored since ATSC-07."""
    from ..db.models import ApplicationRow, DocumentRow

    latest: dict[str, float] = {}
    rows = session.execute(
        select(DocumentRow.application_id, DocumentRow.content)
        .join(ApplicationRow, ApplicationRow.id == DocumentRow.application_id)
        .where(DocumentRow.kind == "ats", ApplicationRow.status != "discarded")
        .order_by(DocumentRow.id)
    ).all()
    for app_id, content in rows:
        score = (content or {}).get("score")
        if score is not None:
            latest[app_id] = float(score)
    return list(latest.values())


def for_store(s: Any) -> CvInsights:
    """`GET /cv/insights` from a `Store`: the Upskills report as its page reads it (the search
    plan's field and the target titles), `cv.profile`'s cached implied results, the packs' ATS
    scores and what a save would re-score."""
    from .store import get_kv

    cv = s.cv()
    field_of = (get_kv(s.s, "target_matrix") or {}).get("field")
    report = upskills.report(s.s, cv, now=s.now, field=field_of, titles=s.get_profile().titles)
    implied = {a.bullet_id: a.phrase for role in s.cv_profile_cached().professional_history for a in role.implied_achievements}
    return build(
        s.s,
        cv,
        now=s.now,
        report=report,
        implied=implied,
        ats_scores=ats_scores(s.s),
        rescore_jobs=s.rescored_on_save(),
        score_allowance=s.score_allowance(),
    )

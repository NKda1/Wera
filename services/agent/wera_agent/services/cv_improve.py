"""15 Dec (M49): "Improve with Luna" — the whole master CV, shorter and stronger, with the keywords
the person's jobs ask for.

Two steps, like the page's dialog:

* **The keywords** (`keywords`, `GET /cv/improve/keywords`, no model call) come from the Upskills
  report over the person's scored jobs (with their search titles, as the CV-strength card reads it):
  the terms the CV already *backs* — quick wins, which a line shows and the skills list doesn't, and
  terms the list names — each with where it's shown, offered by default; and the *gaps*, which the CV
  doesn't show anywhere, offered as a checklist the person ticks only where they're true.
* **The proposal** (`propose`, `POST /cv/improve`): one `cv.improve` call (Luna, the summary tier)
  over the summary, every experience and project bullet, and the skills list. Each rewrite is held
  in code to its own original (`llm_outputs.ImproveReply`): no number, name or skill the line didn't
  have but an allowed keyword, never longer but for the keyword, and the CV's ids. A line that breaks
  a rule is dropped — its original stays — rather than the whole reply asked again.

Nothing is saved: the page shows each changed line before and after, the person accepts or rejects
each, the accepted ones are staged into the editor's draft, and "Update CV" saves them (`PUT /cv`).
A request that can't be worked on is refused before any call, so it spends nothing.
"""

import re

import logfire
from sqlalchemy.orm import Session

from ..domain.vocab import master_cv_text, normalise_term
from ..errors import ApiError
from ..llm.gateway import PENDING, structured
from ..llm.prompts import cv_text, untrusted
from ..schemas.cv import (
    ImproveGap,
    ImproveIn,
    ImproveKeywords,
    ImproveLine,
    ImproveProposal,
    ImproveSkills,
    ImproveSummary,
    ImproveTerm,
    MasterCV,
)
from ..schemas.llm_outputs import ImproveReply, skill_key
from ..schemas.profile import SearchProfile
from . import upskills

TASK = "cv.improve"
# The most backed terms offered (quick wins first), and the most gaps; `ImproveIn` takes as many.
MAX_BACKED = 15
MAX_GAPS = 20
WHERE_LIMIT = 140
LISTED = "Your skills list"

# The CV's spelling, from the words that differ: "organise" or "organize", "colour" or "color".
_STEMS = (
    "organi|optimi|prioriti|standardi|recogni|reali|utili|summari|customi|speciali|visuali|minimi|maximi|"
    "centrali|digitali|authori|finali|moderni|categori|synchroni|initiali|normali|characteri|monetis|monetiz"
)
_GB = re.compile(
    rf"\b(?:(?:{_STEMS})s(?:e|ed|es|ing|ation|ations|er|ers)|analys(?:e|ed|es|ing)|colour\w*|behaviour\w*|"
    r"favour\w*|modelling|modelled|travelled|centre|centres|catalogue\w*)\b",
    re.I,
)
_US = re.compile(
    rf"\b(?:(?:{_STEMS})z(?:e|ed|es|ing|ation|ations|er|ers)|analyz(?:e|ed|es|ing)|color\w*|behavior\w*|"
    r"favor\w*|modeling|modeled|traveled|center|centers|catalog|catalogs)\b",
    re.I,
)


def _refuse(message: str, fields: dict[str, str] | None = None) -> ApiError:
    return ApiError(422, "VALIDATION", message, fields)


def _model(session: Session) -> str:
    calls = [c for c in session.info.get(PENDING, []) if c.get("task") == TASK and c.get("ok")]
    return str(calls[-1]["model"] if calls else "unknown")[:128]


def _clip(text: str, limit: int = WHERE_LIMIT) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def spelling_of(cv: MasterCV) -> str:
    """How the CV spells the words British and US English spell differently, for the prompt. Said
    as the CV writes them when it has none of them, or as many of each."""
    text = master_cv_text(cv)
    gb, us = len(_GB.findall(text)), len(_US.findall(text))
    if gb > us:
        return "British: organise, analyse, colour, modelling"
    if us > gb:
        return "US: organize, analyze, color, modeling"
    return "as the CV already writes it"


def keywords(session: Session, cv: MasterCV, profile: SearchProfile, now: int) -> ImproveKeywords:
    """`GET /cv/improve/keywords`: the backed terms and the gaps, from the Upskills report over the
    person's scored jobs. No model call."""
    report = upskills.report(session, cv, now=now, titles=list(profile.titles))
    backed: list[ImproveTerm] = []
    seen: set[str] = set()

    def offer(term: str, jobs: int, where: str, status: str) -> None:
        key = normalise_term(term)
        if key and key not in seen and len(backed) < MAX_BACKED:
            seen.add(key)
            backed.append(ImproveTerm(term=term, jobs=jobs, where=_clip(where), status=status))  # type: ignore[arg-type]

    for w in report.quick_wins:
        if w.jobs > 0:
            offer(w.term, w.jobs, w.line or LISTED, "quick_win")
    for d in sorted(report.demand, key=lambda d: d.jobs, reverse=True):
        if d.status == "covered" and d.jobs > 0:
            offer(d.term, d.jobs, LISTED, "listed")
    gaps = [ImproveGap(term=u.term, jobs=u.jobs) for u in report.missing if u.jobs > 0 and normalise_term(u.term) not in seen]
    return ImproveKeywords(jobs=report.jobs_considered, backed=backed, gaps=gaps[:MAX_GAPS])


def _has_lines(cv: MasterCV) -> bool:
    return bool(
        (cv.summary and cv.summary.text.strip()) or any(b.text.strip() for r in [*cv.experience, *cv.projects] for b in r.bullets)
    )


def allowed_terms(body: ImproveIn, offered: ImproveKeywords) -> tuple[list[str], list[str]]:
    """The backed terms the person kept and the gaps they ticked, as the keywords list spells them.
    Refused when a ticked gap isn't on the list now (the page's list was older than the report)."""
    gaps = {normalise_term(g.term): g.term for g in offered.gaps}
    ticked: list[str] = []
    for raw in body.gaps:
        term = gaps.get(normalise_term(raw))
        if term is None:
            raise _refuse(
                f"“{_clip(raw, 60)}” isn't one of your gaps any more. Close this and open Improve again.",
                {"gaps": "Tick only skills from the list"},
            )
        if term not in ticked:
            ticked.append(term)
    skip = {normalise_term(t) for t in body.skip}
    kept = [t.term for t in offered.backed if normalise_term(t.term) not in skip]
    return kept, ticked


def _vocabulary(session: Session, cv: MasterCV, offered: ImproveKeywords) -> list[str]:
    """Every skill term a rewrite may not name unless its original does or it is allowed: the CV
    strength review's vocabulary, and every gap — so an unticked gap can't slip in."""
    from .cv_strength import _vocabulary as strength_vocabulary

    return list(
        dict.fromkeys([*strength_vocabulary(session, cv), *(g.term for g in offered.gaps), *(t.term for t in offered.backed)])
    )


def _terms_text(label: str, terms: list[str], lines: list[str]) -> str:
    if not terms:
        return f"{label}: none."
    return untrusted(label, "\n".join(lines))


def propose(
    session: Session, cv: MasterCV, body: ImproveIn, *, offered: ImproveKeywords, titles: list[str] | None = None
) -> ImproveProposal:
    """`POST /cv/improve`: Luna's rewrite of the summary, the bullets and the skills list, held to
    each original in code. Saves nothing. Budget, key and reply errors are the gateway's."""
    if not _has_lines(cv):
        raise _refuse("Your CV has no summary or lines for Luna to improve yet. Add some first, or import your CV.")
    kept, ticked = allowed_terms(body, offered)
    allowed = [*kept, *ticked]
    by_term = {t.term: t for t in offered.backed}
    backed_lines = [f"- {t} (shown in: {by_term[t].where})" for t in kept]
    gap_lines = [f"- {t}" for t in ticked]
    reply = structured(
        session,
        TASK,
        ImproveReply,
        {
            "cv": cv_text(cv, home=False),
            "skills": ", ".join(s.name for s in cv.skills) or "(none)",
            "titles": ", ".join(titles or []) or "(none given)",
            "spelling": spelling_of(cv),
            "backed": _terms_text(
                "Allowed keywords the applicant's CV already shows, and where (from job posts)", kept, backed_lines
            ),
            "ticked": _terms_text(
                "Allowed keywords the applicant has confirmed are true for them, though the CV doesn't show them yet "
                "(from job posts) — work each in only where a line's work plainly used it, else add it to `skills` only",
                ticked,
                gap_lines,
            ),
        },
        context={
            "cv": cv,
            "allowed": allowed,
            "gaps": [g.term for g in offered.gaps],
            "vocabulary": _vocabulary(session, cv, offered),
        },
    )
    if reply.dropped:
        logfire.info("cv.improve dropped {n} line(s)", n=len(reply.dropped), dropped=reply.dropped)

    roles = {b.id: (r.id, b.text) for r in [*cv.experience, *cv.projects] for b in r.bullets}
    lines = [
        ImproveLine(id=x.id, role_id=roles[x.id][0], before=roles[x.id][1], after=x.text, keywords=x.keywords)
        for x in reply.lines
    ]
    summary = (
        ImproveSummary(before=cv.summary.text, after=reply.summary.text, keywords=reply.summary.keywords)
        if reply.summary is not None and cv.summary is not None
        else None
    )
    skills = None
    before = [s.name for s in cv.skills]
    if reply.skills is not None and reply.skills != before:
        own = {skill_key(n) for n in before}
        skills = ImproveSkills(before=before, after=reply.skills, added=[n for n in reply.skills if skill_key(n) not in own])
    used = {
        normalise_term(k)
        for k in [
            *(k for x in lines for k in x.keywords),
            *(summary.keywords if summary else []),
            *(skills.added if skills else []),
        ]
    }
    return ImproveProposal(
        summary=summary,
        lines=lines,
        skills=skills,
        unused=[k for k in allowed if normalise_term(k) not in used],
        model=_model(session),
    )

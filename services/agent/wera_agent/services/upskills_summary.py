"""The Upskills page's AI summary (3 Dec): the easiest wins to add to the master CV, and how far
each would lift its ATS coverage.

**Code chooses and measures; the model writes.** The candidates come from the report, easiest
first — quick wins (a CV line backs them, the skills list doesn't name them), then gaps with a
related skill the CV shows (`Upskill.close_to`), then the most-asked gaps — each measured in code
(`upskills.ats_uplift`), and the best `CANDIDATES` of them by (easiness, uplift) are sent. One call
(`upskills.summary`, its own tier) picks 3–5 and writes, for each, what to add and where, and a
two-sentence overview. Then every `uplift_pts`, `jobs` and `status` is code's, a term that wasn't
offered is dropped, and `combined_uplift_pts` and `baseline_pct` are code's too.

**Kept per report version** in kv `upskills_ai_summary:<version>` (per account), so showing it
again costs nothing; a version with no summary yet shows the latest older one as stale. The last
`KEEP` are kept; older ones are let go when a new one is written.

**What is sent**: the candidate terms (the posts' words, as untrusted data) with code's numbers and
statuses, the CV line a quick win is in, the related skills the CV shows, and an outline of the CV's
sections (role titles, the skills list's size). No contact details (the gateway redacts them).

**A line for a skill the person has** (4 Dec, M7): `suggest_line`, behind the summary's "I have
this". One `upskills.line` call writes one bullet for one of the CV's roles, held to the CV in code
(`llm_outputs.UpskillsLineReply`: one sentence, the skill named, no number or name the CV doesn't
have). Nothing is saved here: the page shows the line editable and saves it with the skill, in one
CV save, only when the person presses Save.
"""

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import iso
from ..db.models import KvRow
from ..db.session import account_of
from ..domain.vocab import group_key
from ..errors import ApiError
from ..llm.gateway import PENDING, structured
from ..llm.prompts import roles_text, untrusted
from ..schemas.cv import MasterCV
from ..schemas.llm_outputs import UpskillsLineReply, UpskillsSummaryReply
from ..schemas.upskills import UpskillsAiSummary, UpskillsAiSummaryState, UpskillsLine, UpskillsReport, UpskillsWin
from . import upskills

TASK = "upskills.summary"
KEY = "upskills_ai_summary:"
# Candidates sent to the model, easiest first; it returns 3–5 of them.
CANDIDATES = 8
# Summaries kept, newest first: the current one and a few to show as stale while a new one is written.
KEEP = 3
STATUS_TEXT = {"quick_win": "on the CV, not in skills", "missing": "not on the CV"}
EASE = {0: "easiest: listing it is enough", 1: "close: a related skill is on the CV", 2: "new to learn"}


@dataclass
class Candidate:
    term: str
    status: str  # "quick_win" or "missing"
    tier: int  # 0 quick win, 1 a gap with a related skill on the CV, 2 any other gap
    uplift_pts: float = 0.0
    jobs: int = 0
    line: str = ""  # a quick win's CV line
    close_to: list[str] = field(default_factory=list)
    merged: list[str] = field(default_factory=list)


def candidates(report: UpskillsReport) -> list[Candidate]:
    """Every term the summary could offer, easiest first, one a skill: the report's quick wins,
    then its gaps with a related skill on the CV, then the rest of its gaps, most asked first.
    Measured later (`measure`)."""
    out: dict[str, Candidate] = {}
    for w in report.quick_wins:
        out.setdefault(group_key(w.term), Candidate(w.term, "quick_win", 0, line=w.line, merged=list(w.merged)))
    for u in report.missing:
        if u.close_to:
            out.setdefault(group_key(u.term), Candidate(u.term, "missing", 1, close_to=list(u.close_to), merged=list(u.merged)))
    for u in sorted(report.missing, key=lambda u: (-u.jobs, u.term.lower())):
        out.setdefault(group_key(u.term), Candidate(u.term, "missing", 2, merged=list(u.merged)))
    return list(out.values())


def measure(session: Session, cv: MasterCV, cands: list[Candidate], *, now: int) -> tuple[list[Candidate], upskills.Uplift]:
    """The best `CANDIDATES` by (easiness, uplift), each with code's numbers, and the measurement."""
    uplift = upskills.ats_uplift(session, cv, [c.term for c in cands], now=now, merged={c.term: c.merged for c in cands})
    for c in cands:
        c.uplift_pts, c.jobs = uplift.terms[c.term].uplift_pts, uplift.terms[c.term].jobs
    asked = [c for c in cands if c.jobs > 0]
    return sorted(asked, key=lambda c: (c.tier, -c.uplift_pts, -c.jobs, c.term.lower()))[:CANDIDATES], uplift


def outline(cv: MasterCV) -> str:
    """The CV's sections, for `where_on_cv`: role titles and organisations, and what else it has."""
    lines = ["CV outline:"]
    for label, roles in (("Experience", cv.experience), ("Projects", cv.projects)):
        if roles:
            lines.append(f"- {label}: " + "; ".join(f"{r.title} at {r.org}" for r in roles[:6]))
    if cv.education:
        lines.append("- Education: " + "; ".join(e.degree for e in cv.education[:3]))
    lines.append(f"- Skills list: {len(cv.skills)} skills")
    return "\n".join(lines)


def prompt_block(cands: list[Candidate], uplift: upskills.Uplift) -> str:
    """The candidates as the prompt reads them. The terms and lines are inside the untrusted block;
    the numbers beside them are code's."""
    lines = [
        f"The CV covers {uplift.baseline_pct:.1f}% of the keywords of {uplift.jobs} scored jobs on average.",
        "Candidates, easiest first:",
    ]
    for c in cands:
        lines.append(f"- term: {c.term}")
        lines.append(f"  status: {STATUS_TEXT[c.status]}; {EASE[c.tier]}")
        lines.append(f"  jobs asking: {c.jobs} of {uplift.jobs}; ATS uplift: +{c.uplift_pts:.1f} points")
        if c.line:
            lines.append(f"  on the CV in: {c.line}")
        if c.close_to:
            lines.append(f"  related on the CV: {', '.join(c.close_to)}")
    return untrusted("Upskills candidates from job posts", "\n".join(lines))


def _model(session: Session, task: str = TASK) -> str:
    calls = [c for c in session.info.get(PENDING, []) if c.get("task") == task and c.get("ok")]
    return str(calls[-1]["model"] if calls else "unknown")[:128]


def _kept(session: Session) -> list[UpskillsAiSummary]:
    """This account's kept summaries, newest first."""
    rows = session.scalars(select(KvRow).where(KvRow.user_id == account_of(session), KvRow.key.like(f"{KEY}%"))).all()
    out: list[UpskillsAiSummary] = []
    for row in rows:
        try:
            out.append(UpskillsAiSummary.model_validate(row.value))
        except ValueError:
            continue
    return sorted(out, key=lambda s: s.created_at, reverse=True)


def kept_for(session: Session, version: str) -> UpskillsAiSummary | None:
    from .store import get_kv

    value = get_kv(session, f"{KEY}{version}")
    try:
        return UpskillsAiSummary.model_validate(value) if value else None
    except ValueError:
        return None


def state(session: Session, version: str) -> UpskillsAiSummaryState:
    """`GET /upskills/summary`: the summary for this report version; else the newest older one,
    marked stale; else none. Never a model call."""
    if (current := kept_for(session, version)) is not None:
        return UpskillsAiSummaryState(summary=current)
    older = _kept(session)
    return UpskillsAiSummaryState(summary=older[0], stale=True) if older else UpskillsAiSummaryState()


def _keep(session: Session, summary: UpskillsAiSummary) -> None:
    from .store import set_kv

    set_kv(session, f"{KEY}{summary.version}", summary.model_dump(mode="json"))
    session.flush()
    for old in _kept(session)[KEEP:]:
        row = session.get(KvRow, (account_of(session), f"{KEY}{old.version}"))
        if row is not None:
            session.delete(row)


def write(
    session: Session, cv: MasterCV, report: UpskillsReport, *, version: str, now: int, force: bool = False
) -> UpskillsAiSummary:
    """`POST /upskills/summary`: the summary for this report version — the kept one unless `force`,
    else written now with one model call and kept. Raises the gateway's `ApiError`s (budget, key,
    a bad reply) unchanged."""
    if not force and (current := kept_for(session, version)) is not None:
        return current
    cands, uplift = measure(session, cv, candidates(report), now=now)
    if not cands:
        # Nothing to pick from: said in code, no call, and kept like any other.
        summary = UpskillsAiSummary(
            version=version,
            overview="There's nothing to add yet: WERA needs scored jobs that ask for skills your CV doesn't list.",
            wins=[],
            combined_uplift_pts=0.0,
            baseline_pct=uplift.baseline_pct,
            model="none",
            created_at=iso(now),
        )
        _keep(session, summary)
        return summary
    reply = structured(
        session,
        TASK,
        UpskillsSummaryReply,
        {"candidates": prompt_block(cands, uplift) + "\n\n" + outline(cv)},
        context={
            "terms": [c.term for c in cands],
            # For the demo responder only (DEMO-02); the real path never reads these.
            "candidates": [{"term": c.term, "status": c.status, "close_to": c.close_to} for c in cands],
        },
    )
    by_term = {c.term.lower(): c for c in cands}
    wins: list[UpskillsWin] = []
    for win in reply.wins:
        c = by_term.get(win.term.strip().lower())
        if c is None or c.term in {w.term for w in wins}:
            continue
        wins.append(
            UpskillsWin(
                term=c.term,
                status=c.status,  # type: ignore[arg-type]
                action=win.action,
                where_on_cv=win.where_on_cv,
                uplift_pts=c.uplift_pts,
                jobs=c.jobs,
            )
        )
    summary = UpskillsAiSummary(
        version=version,
        overview=reply.overview,
        wins=wins,
        combined_uplift_pts=round(uplift.combined([w.term for w in wins]), 2),
        baseline_pct=uplift.baseline_pct,
        model=_model(session),
        created_at=iso(now),
    )
    _keep(session, summary)
    return summary


# ---- 4 Dec (M7): a CV line for a skill the person says they have ----

LINE_TASK = "upskills.line"
# Job titles shown as evidence of how posts use the term; a few say enough.
LINE_EXAMPLES = 3


def term_evidence(report: UpskillsReport, term: str) -> str:
    """What the report knows of `term`, for the line's prompt: how many jobs ask, a few of their
    titles, the related skills the CV shows, the analyst's note on how to show it, and the CV line a
    quick win is already in. Found by `group_key`, so any spelling the posts used finds it; the
    near-miss view is read too. Employers are left out — the line may name none the CV doesn't."""
    key = group_key(term)
    view = report.with_near_misses
    out: list[str] = []
    for w in [*report.quick_wins, *(view.quick_wins if view else [])]:
        if group_key(w.term) == key:
            out.append(f"The CV already mentions it in: {w.line}")
            if w.evidence:
                out.append(f"How to show it: {w.evidence}")
            break
    for u in [*report.missing, *(view.missing if view else [])]:
        if key in {group_key(s) for s in [u.term, *u.spellings, *u.merged]}:
            out.append(f"Jobs asking for it: {u.jobs + u.near_misses}")
            if titles := list(dict.fromkeys(e.title for e in u.examples))[:LINE_EXAMPLES]:
                out.append("Job titles asking: " + "; ".join(titles))
            if u.close_to:
                out.append("Related skills the CV shows: " + ", ".join(u.close_to))
            if u.evidence:
                out.append(f"How to show it: {u.evidence}")
            break
    return "\n".join(out) or "No job in the report names it yet."


def suggest_line(session: Session, cv: MasterCV, report: UpskillsReport, term: str, role_id: str | None = None) -> UpskillsLine:
    """`POST /upskills/summary/line`: one bullet for `term` under one of the CV's roles — `role_id`
    when the person picked one, else the role Luna thinks fits best. Saves nothing.

    Refused (422) when the CV has no role to put a line under, or `role_id` isn't one of its roles —
    both before any call, so neither spends. Budget, key and reply errors are the gateway's, as for
    the summary."""
    term = " ".join(term.split())
    roles = [r.id for r in cv.experience]
    if not roles:
        raise ApiError(422, "VALIDATION", "Add a role under Experience first, then Luna can suggest a line for it.")
    if role_id and role_id not in roles:
        raise ApiError(
            422, "VALIDATION", "That role isn't on your CV any more. Pick another one.", {"roleId": "Pick a role on your CV"}
        )
    role = f"Write the line for the role {role_id}." if role_id else "Pick the role where the skill fits best."
    reply = structured(
        session,
        LINE_TASK,
        UpskillsLineReply,
        {
            "skill": untrusted("The skill, and how job posts ask for it", f"Skill: {term}\n{term_evidence(report, term)}"),
            "roles": roles_text(cv),
            "role": role,
        },
        context={"cv": cv, "term": term, "roles": roles, "role_id": role_id},
    )
    return UpskillsLine(term=term, line=reply.line, role_id=reply.role_id, model=_model(session, LINE_TASK))

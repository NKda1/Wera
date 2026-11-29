"""The Upskills analyst (UPSK-08, 22 Nov): labels and explains the gaps, never counts them.

Upskills is arithmetic over the posts' keywords (`services.upskills`), which is why it is cheap
and consistent, and why it explains nothing: "financial models" and "financial modelling" were
two gaps, a trait could slip past `not_a_skill`, and a row said how many jobs ask for a thing but
not what would show it on a CV. One fast-tier call (`upskills.analyse`, reasoning off) a search
labels the gap terms not yet labelled for this CV version, at most `upskills.analyst_terms` (40):

* `same_as` — another term of the report it is a spelling or plain synonym of;
* `kind` — skill, qualification, tool or trait;
* `evidence` — one short line on what would close the gap;
* `family_note` — optionally, who mostly asks.

**What is sent** is the report's terms and the posts' words about them — the spellings seen, the
category in code, the role families asking (UPSK-07), one short line from a posting — wrapped as
untrusted data. Where the CV stands on a term (missing, or a line but not the skills list) comes
from code; no CV text is sent.

**Kept** in `skill_notes` (migration 0018), one row per term group key and CV version, so a term
is never sent twice and a search with nothing new makes no call. A term the reply leaves out isn't
kept, and is asked again next search.

**Applied in code** by `upskills.report`, which checks each field again: the counts, the lifts,
the charts and the order stay arithmetic.

**The summary** (23 Nov): two or three sentences on what the jobs ask of this CV and where to start,
from the same call when terms are sent, or else a small call of its own (the same task, no terms) at
most once a day while the report has moved since the last one. Kept in kv `upskills_summary:<cv
version>` with the report fingerprint it was written for (`upskills.version`). What it says is
held to the report in code (`held_to_report`): a sentence naming a skill the report doesn't, or a
number its overview doesn't give, is dropped.

**A failure costs the notes, never the search**: the call runs after the search, on the near-miss
thread (`graphs.search_pipeline._near_misses`), and `after_search` logs anything that goes wrong
rather than raising it.
"""

import re
from dataclasses import dataclass, field
from typing import Any

import logfire
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import iso, parse_ms
from ..config import wera
from ..db.models import JobRow, SkillNoteRow
from ..db.session import owned, transaction
from ..domain.vocab import group_key, normalise_text, text_has_term
from ..errors import ApiError
from ..llm.gateway import PENDING, structured
from ..llm.prompts import untrusted
from ..schemas.cv import MasterCV
from ..schemas.llm_outputs import UpskillsNotes
from ..schemas.upskills import QuickWin, Upskill, UpskillsReport
from . import upskills

TASK = "upskills.analyse"
# One line from a posting per term, this long at most: enough to show how the post uses it.
EXAMPLE_CHARS = 160
# Other report terms named for `same_as` only, beside the batch: the ones a merge could point at.
OTHER_TERMS = 60
STATUS_TEXT = {"missing": "not on the CV", "quick_win": "on the CV, not in skills"}
# The summary (23 Nov): kept per CV version; written alone, with no terms to send, once a day at most.
SUMMARY_KEY = "upskills_summary:"
SUMMARY_EVERY_MS = 24 * 60 * 60 * 1000
# How much of the report the overview names: the summary may name only these.
OVERVIEW_GAPS, OVERVIEW_WINS, OVERVIEW_SHOWN = 8, 5, 5
NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


@dataclass
class Term:
    key: str  # the group key Upskills counts it under, and the cache's key
    term: str
    spellings: list[str]
    category: str | None
    status: str  # "missing" or "quick_win"
    families: list[str] = field(default_factory=list)
    example: str = ""


@dataclass
class Analysed:
    """What one pass did, for the logs and the CLI."""

    pending: int = 0  # gap terms not labelled for this CV version
    sent: int = 0  # sent in the one call (or, on a dry run, that would be)
    labelled: int = 0
    merged: int = 0
    error: str | None = None
    terms: list[str] = field(default_factory=list)
    # 23 Nov: whether a summary was asked for (with the terms, or alone), and what was kept.
    summary_asked: bool = False
    summary: str | None = None


def _example(session: Session, job_ids: list[str], spellings: list[str]) -> str:
    """The first line of an asking job's post that names the term, cut to `EXAMPLE_CHARS`."""
    for job_id in job_ids:
        row = owned(session, JobRow, job_id)
        text = str(((row.data if row else None) or {}).get("descriptionMd") or "")
        for line in text.splitlines():
            line = line.strip(" -*•\t")
            if line and any(text_has_term(line, s) for s in spellings):
                return line if len(line) <= EXAMPLE_CHARS else line[: EXAMPLE_CHARS - 1].rsplit(" ", 1)[0] + "…"
    return ""


def _gaps(report: UpskillsReport) -> list[Upskill | QuickWin]:
    """The report's gap rows, most important first: the gaps (with the near misses, then
    without), then the quick wins. One a term."""
    view = report.with_near_misses
    rows: list[Upskill | QuickWin] = [
        *(view.missing if view else []),
        *report.missing,
        *(view.quick_wins if view else []),
        *report.quick_wins,
    ]
    out: dict[str, Upskill | QuickWin] = {}
    for row in rows:
        out.setdefault(group_key(row.term), row)
    return list(out.values())


def pending(session: Session, cv: MasterCV, *, now: int, cap: int) -> tuple[list[Term], list[str], int]:
    """The gap terms to send, up to `cap`; the report's other terms, for `same_as`; and how many
    gap terms are unlabelled in all. Built from the report as it stands, notes applied."""
    return _pending(session, cv, upskills.report(session, cv, now=now), cap=cap)


def _pending(session: Session, cv: MasterCV, report: UpskillsReport, *, cap: int) -> tuple[list[Term], list[str], int]:
    labelled = set(upskills.notes_for(session, cv.version))
    fresh = [row for row in _gaps(report) if group_key(row.term) not in labelled]
    batch: list[Term] = []
    for row in fresh[:cap]:
        spellings = list(dict.fromkeys([row.term, *getattr(row, "spellings", [])]))
        if isinstance(row, Upskill):
            ids = [e.id for e in row.examples] + [e.job_id for e in row.near_miss_examples if e.job_id]
            families = [f"{f.label.lower()} {f.jobs + f.near_misses}" for f in row.families[:3]]
            status = "missing"
        else:
            ids, families, status = [], [], "quick_win"
        batch.append(
            Term(
                key=group_key(row.term),
                term=row.term,
                spellings=spellings[:6],
                category=row.category,
                status=status,
                families=families,
                example=_example(session, ids, spellings),
            )
        )
    sent = {t.key for t in batch}
    view = report.with_near_misses
    names = [*(d.term for d in (view.demand if view else report.demand)), *(r.term for r in _gaps(report))]
    others = [n for n in dict.fromkeys(names) if group_key(n) not in sent][:OTHER_TERMS]
    return batch, others, len(fresh)


def overview(report: UpskillsReport) -> str:
    """The report as the summary is written from: counts from code, terms the posts used. The
    summary may name only what this names (`report_terms`) and use only its numbers."""
    n = report.jobs_considered
    lines = [f"Report overview: {n} scored job{'' if n == 1 else 's'} in the last {report.window_days} days."]
    if report.missing:
        gaps = [
            f"{u.term} ({u.jobs} of {n} jobs{', ' + u.category if u.category else ''})" for u in report.missing[:OVERVIEW_GAPS]
        ]
        lines.append("Not on the CV, most important first: " + "; ".join(gaps))
    if report.quick_wins:
        wins = [f"{w.term} ({w.jobs} of {n} jobs)" for w in report.quick_wins[:OVERVIEW_WINS]]
        lines.append("On the CV but not in its skills list (quick wins): " + "; ".join(wins))
    shown = [d.term for d in report.demand if d.status == "covered"][:OVERVIEW_SHOWN]
    if shown:
        lines.append("Most-asked skills the CV lists: " + "; ".join(shown))
    return "\n".join(lines)


def report_terms(report: UpskillsReport) -> list[str]:
    """Every term the overview names, with the spellings merged into it."""
    out: list[str] = []
    for u in report.missing[:OVERVIEW_GAPS]:
        out += [u.term, *u.spellings, *u.merged]
    for w in report.quick_wins[:OVERVIEW_WINS]:
        out += [w.term, *w.merged]
    out += [d.term for d in report.demand if d.status == "covered"][:OVERVIEW_SHOWN]
    return list(dict.fromkeys(t for t in out if t.strip()))


def held_to_report(text: str | None, *, allowed: list[str], vocabulary: list[str], numbers: str) -> str | None:
    """The summary with every sentence dropped that names a skill outside `allowed` — any term of
    `vocabulary` (every keyword the posts asked for, the CV's skills) left once the allowed terms
    are taken out, so "financial modelling" allowed doesn't trip on "modelling" — or a number that
    isn't in `numbers` (the overview). None when nothing is left."""
    if not text:
        return None
    keys = {group_key(t).lower() for t in allowed}
    others = [t for t in dict.fromkeys(vocabulary) if len(t) > 1 and group_key(t).lower() not in keys]
    given = set(NUMBER.findall(numbers))
    kept: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        rest = normalise_text(sentence)
        for term in sorted(allowed, key=len, reverse=True):
            rest = re.sub(rf"(?<!\w){re.escape(normalise_text(term))}(?!\w)", " ", rest, flags=re.IGNORECASE)
        if any(text_has_term(rest, t) for t in others) or any(n not in given for n in NUMBER.findall(sentence)):
            continue
        kept.append(sentence)
    return " ".join(kept) or None


def _vocabulary(session: Session, cv: MasterCV) -> list[str]:
    """What counts as naming a skill: every keyword term the scored posts and near misses asked
    for, the CV's own skills, and the common tech the citation guard watches for."""
    from ..db.models import FitReportRow, JobSignalRow
    from ..domain.guard import COMMON_TECH

    terms: list[str] = [*COMMON_TECH, *(t for s in cv.skills for t in [s.name, *(s.aliases or [])])]
    for evidence in session.scalars(select(FitReportRow.evidence)):
        terms += [str(k.get("term") or "") for k in (evidence or {}).get("keywords") or []]
    for keywords in session.scalars(select(JobSignalRow.keywords)):
        terms += [str(k.get("term") or "") for k in keywords or []]
    return [t.strip() for t in dict.fromkeys(terms) if t.strip()]


def summary_for(session: Session, cv_version: int) -> str | None:
    """The kept summary for this CV version, or None until one is written."""
    from .store import get_kv

    return (get_kv(session, f"{SUMMARY_KEY}{cv_version}") or {}).get("text") or None


def prompt_block(batch: list[Term], others: list[str], overview_text: str | None = None) -> str:
    """The terms as the prompt reads them, every word from a post inside the untrusted block. With
    `overview_text` (23 Nov), the report overview the summary is written from, inside it too."""
    lines: list[str] = []
    for t in batch:
        lines.append(f"- term: {t.term}")
        if len(t.spellings) > 1:
            lines.append(f"  spellings: {', '.join(t.spellings)}")
        lines.append(f"  status: {STATUS_TEXT[t.status]}")
        lines.append(f"  category: {t.category or 'none'}")
        if t.families:
            lines.append(f"  asked by: {', '.join(t.families)}")
        if t.example:
            lines.append(f"  example: {t.example}")
    if others:
        lines += ["", "Other report terms (for same_as only, no note): " + "; ".join(others)]
    if not batch:
        lines.insert(0, "(No terms to label this time.)")
    if overview_text:
        lines += ["", overview_text]
    return untrusted("Upskills terms and lines from job posts", "\n".join(lines))


def _model(session: Session) -> str:
    """The model that answered: this unit of work's newest successful call of the task, which
    the gateway keeps on the session until it commits (`gateway._record`); `structured` returns
    only the reply."""
    calls = [c for c in session.info.get(PENDING, []) if c.get("task") == TASK and c.get("ok")]
    return str(calls[-1]["model"] if calls else "unknown")[:128]


def analyse(cv: MasterCV, *, now: int, dry_run: bool = False) -> Analysed:
    """One pass: the unlabelled gap terms of this CV version, in one call at most, kept — and the
    summary, in that call or (with no terms to send) one of its own, when it is due.

    Raises nothing the model can cause: an `ApiError` (budget, a refused or bad reply) is logged
    and costs this pass its notes. A dry run counts what it would send and calls nothing."""
    from .store import get_kv, set_kv

    out = Analysed()
    cap = wera().upskills.analyst_terms
    if cap <= 0:
        return out
    with transaction() as session:
        report = upskills.report(session, cv, now=now)
        batch, others, out.pending = _pending(session, cv, report, cap=cap)
        out.sent, out.terms = len(batch), [t.term for t in batch]
        # The summary: with the terms whenever the report moved since it was written; alone at
        # most once a day. Not for an empty report — there is nothing to say.
        key = f"{SUMMARY_KEY}{cv.version}"
        kept: dict[str, Any] = get_kv(session, key) or {}
        moved = report.jobs_considered > 0 and kept.get("version") != upskills.version(session, cv)
        tried = str(kept.get("triedAt") or "")
        out.summary_asked = moved and (bool(batch) or not tried or now - parse_ms(tried) >= SUMMARY_EVERY_MS)
        if dry_run or (not batch and not out.summary_asked):
            return out
        by_name: dict[str, Term] = {}
        for t in batch:
            for name in [t.term, *t.spellings]:
                by_name.setdefault(name.lower(), t)
        # `same_as` may name a batch term (under any of its spellings) or another term of the report.
        known = {
            **{group_key(n).lower(): group_key(n) for n in others},
            **{t.key.lower(): t.key for t in batch},
            **{k: t.key for k, t in by_name.items()},
        }
        overview_text = overview(report) if out.summary_asked else None
        try:
            reply = structured(
                session,
                TASK,
                UpskillsNotes,
                {"terms": prompt_block(batch, others, overview_text)},
                context={
                    "terms": list(by_name),
                    # For the demo responder only (DEMO-02); the real path never reads these.
                    "upskills": [{"term": t.term, "category": t.category, "status": t.status} for t in batch],
                    "overview": [u.term for u in report.missing[:2]] if out.summary_asked else None,
                },
            )
        except ApiError as exc:
            logfire.warn("Upskills analyst: no notes this time ({code})", code=exc.code)
            out.error = exc.code
            if out.summary_asked:
                set_kv(session, key, {**kept, "triedAt": iso(now)})
            return out
        model, at = _model(session), iso(now)
        done: set[str] = set()
        for note in reply.notes:
            t = by_name.get(note.term.strip().lower())
            if t is None or t.key in done:
                continue
            done.add(t.key)
            same = note.same_as and (known.get(note.same_as.strip().lower()) or known.get(group_key(note.same_as).lower()))
            same = same if same and same != t.key else None
            out.merged += same is not None
            session.merge(
                SkillNoteRow(
                    term=t.key,
                    cv_version=cv.version,
                    kind=note.kind,
                    same_as=same,
                    evidence=note.evidence,
                    family_note=note.family_note,
                    model=model,
                    created_at=at,
                )
            )
        out.labelled = len(done)
        if out.summary_asked:
            session.flush()  # the notes just written are part of the fingerprint the summary is for
            out.summary = held_to_report(
                reply.summary,
                allowed=report_terms(report),
                vocabulary=_vocabulary(session, cv),
                numbers=overview_text or "",
            )
            set_kv(
                session,
                key,
                {"text": out.summary, "version": upskills.version(session, cv), "at": at, "triedAt": at, "model": model},
            )
    logfire.info(
        "Upskills analyst labelled {labelled} of {sent} gap terms ({merged} merged, {pending} were new)",
        labelled=out.labelled,
        sent=out.sent,
        merged=out.merged,
        pending=out.pending,
    )
    return out


def after_search(cv: Any, *, now: int) -> Analysed | None:
    """The pass a search runs on its near-miss thread: never raises, so a failure costs the
    notes and never the search."""
    if cv is None or wera().upskills.analyst_terms <= 0:
        return None
    try:
        return analyse(cv, now=now)
    except Exception:  # noqa: BLE001 — labels for Upskills, never anything a search waits on
        logfire.exception("Upskills analyst failed")
        return None

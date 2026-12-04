"""CV strength (4 Dec, M9): the master CV reviewed against every job the person's searches scored.

The user: "this service is going to be acting as a reviewer comparing the CV against what the
industry is looking for … so at a glance one knows what's wrong with their CV." So the master CV
editor opens on one number — the mean fit of every scored job in the window — and what it is made
of: the four fit parts with the weakest marked, how each search title does, and the gaps Upskills
already lists. Then, on a click, Luna puts that into two or three sentences.

**Code measures, the model only words it.** Every number is arithmetic over the stored fit reports:
* **Which jobs count** is Upskills' rule (`upskills._counts`): scored, first seen in the window, not
  hidden as not a posting or a duplicate, and — after a CV import — scored for the new CV.
* **The totals are the Jobs screen's own**: `scoring.fit_total` with the account's weights and the
  job's freshness, capped when the score could only be rough (`scoring.rough_only`'s rule).
* **A strong match** is the Jobs screen's "good" band and above (`STRONG_AT`, `lib/scoring.ts`
  `scoreBand`), and never a rough-only score — the screen marks those amber, not good.
* **Searches**: WERA doesn't record which query found a job (`Job.found_by` names the run, not the
  title), so each job joins the profile title its own title is most like
  (`dedupe.title_similarity_sorted`, at least `TITLE_MATCH`, or every word of the target in it).
  Only the profile's current titles; a job like none of them is in the totals, not in a search.
* **Gaps** are Upskills' report: quick wins first (at most `WINS_FIRST`), then its gaps by weight.
* **The trend** compares with the jobs still scored against the previous CV version scored, when
  at least `PREVIOUS_MIN` are.

One query reads the fit reports with their jobs (`build`); the Upskills report reads its own, a
fixed number however many jobs there are.

**The review** (`write_review`, task `cv.review`) is kept per strength `version` in kv
`cv_review:<version>`, like the Upskills summary: showing it again costs nothing, and a newer
version shows the last one as stale until the person asks for a rewrite.
"""

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import iso
from ..db.models import FitReportRow, JobRow, KvRow
from ..db.session import account_of
from ..domain.dedupe import normalise_title, title_similarity_sorted
from ..domain.scoring import fit_total, freshness_score
from ..llm.gateway import PENDING, structured
from ..llm.prompts import untrusted
from ..schemas.cv import MasterCV
from ..schemas.cv_strength import CvReview, CvStrength, StrengthGap, StrengthPart, StrengthSearch
from ..schemas.jobs import FitEvidence
from ..schemas.llm_outputs import CvReviewReply
from ..schemas.profile import SearchProfile
from ..schemas.upskills import UpskillsReport
from . import upskills

WINDOW_DAYS = upskills.WINDOW_DAYS
# The Jobs screen's "good" band (`apps/web/lib/scoring.ts` `scoreBand`: 6.5 good, 8 strong). The
# fit bar (`surface.min_fit`, 4) only hides; this is the score a person reads as a match.
STRONG_AT = 6.5
# A job joins the search title its own title is at least this like (token-sorted, 0–1).
TITLE_MATCH = 0.6
GAPS = 6
WINS_FIRST = 3
# Jobs still scored against the previous CV version needed before the trend is shown.
PREVIOUS_MIN = 3
PARTS: dict[str, str] = {
    "core": "Core skills",
    "adjacent": "Adjacent skills",
    "experience": "Experience",
    "eligibility": "Eligibility",
}

TASK = "cv.review"
KEY = "cv_review:"
# Reviews kept, newest first: the current one and a couple to show as stale.
KEEP = 3


@dataclass
class Scored:
    """One counted job: its fit total as the Jobs screen shows it, and what built it."""

    job_id: str
    title: str
    total: float
    rough: bool
    parts: dict[str, float]
    cv_version: int | None
    keywords: list[str]


def _scored(session: Session, cv: MasterCV, *, now: int, days: int) -> list[Scored]:
    """Every counted job's total, in one query (fit reports joined to their jobs)."""
    window, cutoff = now - days * upskills.DAY_MS, upskills.cutoff_of(session)
    weights = upskills._weights(session)
    out: list[Scored] = []
    rows = session.execute(
        select(FitReportRow.evidence, JobRow, FitReportRow.created_at, FitReportRow.cv_version).join(
            JobRow, JobRow.id == FitReportRow.job_id
        )
    ).all()
    for evidence, job, created_at, scored_for in rows:
        if not upskills._counts(job, created_at, scored_for, window=window, cutoff=cutoff):
            continue
        try:
            fit = FitEvidence.model_validate(evidence or {})
        except ValueError:
            continue
        # `scoring.rough_only`: anything less than the full ad is a rough score, capped.
        rough = (job.data or {}).get("descriptionStatus") != "full"
        out.append(
            Scored(
                job_id=job.id,
                title=job.title,
                total=fit_total(fit, freshness_score(job.posted_at, now), weights, rough),
                rough=rough,
                parts={p: getattr(fit, p).score for p in PARTS},
                cv_version=scored_for,
                keywords=[k.term for k in fit.keywords],
            )
        )
    return out


def _strong(j: Scored, strong_at: float) -> bool:
    return not j.rough and j.total >= strong_at


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 1)


def _share(jobs: list[Scored], strong_at: float) -> float:
    return round(sum(_strong(j, strong_at) for j in jobs) / len(jobs), 3)


def _likeness(job_title: str, target: str) -> float:
    """How like a target title a job's title is: 1 when it has every word of the target ("Senior
    AI Engineer, Platform" for "AI Engineer"), else `title_similarity_sorted`."""
    words = set(normalise_title(target).split())
    if words and words <= set(normalise_title(job_title).split()):
        return 1.0
    return title_similarity_sorted(job_title, target)


def search_of(job_title: str, titles: list[str]) -> str | None:
    """The profile title a job's title is most like, at least `TITLE_MATCH`; the first on a tie."""
    best, score = None, 0.0
    for t in titles:
        if (s := _likeness(job_title, t)) >= TITLE_MATCH and s > score:
            best, score = t, s
    return best


def _searches(jobs: list[Scored], titles: list[str], strong_at: float) -> list[StrengthSearch]:
    grouped: dict[str, list[Scored]] = defaultdict(list)
    for j in jobs:
        if (title := search_of(j.title, titles)) is not None:
            grouped[title].append(j)
    out: list[StrengthSearch] = []
    for title, group in grouped.items():
        best = max(group, key=lambda j: (j.total, j.job_id))
        out.append(
            StrengthSearch(
                title=title,
                jobs=len(group),
                score=_mean([j.total for j in group]),
                strong_share=_share(group, strong_at),
                best_job_id=best.job_id,
                best_job_title=best.title,
                best_score=best.total,
            )
        )
    order = {t: i for i, t in enumerate(titles)}
    return sorted(out, key=lambda s: (-s.jobs, order.get(s.title, 0)))


def gaps_of(report: UpskillsReport, *, top: int = GAPS) -> list[StrengthGap]:
    """The report's top gaps: its quick wins first (at most `WINS_FIRST` while gaps remain), then
    its gaps by weight, then any quick wins left. Each term once."""
    wins = [StrengthGap(term=w.term, jobs=w.jobs, status="quick_win") for w in report.quick_wins if w.jobs > 0]
    missing = [StrengthGap(term=u.term, jobs=u.jobs, status="missing") for u in report.missing if u.jobs > 0]
    out: list[StrengthGap] = []
    for g in [*wins[:WINS_FIRST], *missing, *wins[WINS_FIRST:]]:
        if len(out) < top and g.term.lower() not in {o.term.lower() for o in out}:
            out.append(g)
    return out


def _version(cv: MasterCV, jobs: list[Scored], gaps: list[StrengthGap], titles: list[str]) -> str:
    parts = [cv.version, len(jobs), round(sum(j.total for j in jobs), 1), [g.term for g in gaps], titles]
    return hashlib.sha1(repr(parts).encode()).hexdigest()[:16]


def _measure(
    session: Session, cv: MasterCV, profile: SearchProfile, *, now: int, window_days: int
) -> tuple[CvStrength, list[Scored]]:
    jobs = _scored(session, cv, now=now, days=window_days)
    titles = list(profile.titles)
    report = upskills.report(session, cv, now=now, days=window_days, titles=titles)
    gaps = gaps_of(report)
    out = CvStrength(
        version=_version(cv, jobs, gaps, titles),
        cv_version=cv.version,
        window_days=window_days,
        jobs=len(jobs),
        strong_at=STRONG_AT,
    )
    if not jobs:
        out.gaps = gaps
        return out, jobs
    out.score = _mean([j.total for j in jobs])
    out.strong_share = _share(jobs, STRONG_AT)
    parts = [StrengthPart(part=p, label=label, score=_mean([j.parts[p] for j in jobs])) for p, label in PARTS.items()]  # type: ignore[arg-type]
    min(parts, key=lambda p: p.score).weakest = True  # the first of equals
    out.parts = parts
    out.searches = _searches(jobs, titles, STRONG_AT)
    out.gaps = gaps
    # The trend: the newest earlier CV version that still has scores, when enough jobs do.
    earlier = [j.cv_version for j in jobs if j.cv_version is not None and j.cv_version < cv.version]
    if earlier:
        previous = max(earlier)
        before = [j.total for j in jobs if j.cv_version == previous]
        if len(before) >= PREVIOUS_MIN:
            out.previous_score, out.previous_cv_version = _mean(before), previous
    return out, jobs


def build(session: Session, cv: MasterCV, profile: SearchProfile, now: int, window_days: int = WINDOW_DAYS) -> CvStrength:
    """`GET /cv/strength` without the review: the numbers, in code, over the window's scored jobs."""
    return _measure(session, cv, profile, now=now, window_days=window_days)[0]


def with_review(session: Session, cv: MasterCV, profile: SearchProfile, now: int) -> CvStrength:
    """`GET /cv/strength`: the numbers, and the review kept for this version — else the newest older
    one, marked stale. Never a model call."""
    out = build(session, cv, profile, now)
    out.review, out.review_stale = review_state(session, out.version)
    return out


# ---- the review ----


def _kept(session: Session) -> list[CvReview]:
    """This account's kept reviews, newest first."""
    rows = session.scalars(select(KvRow).where(KvRow.user_id == account_of(session), KvRow.key.like(f"{KEY}%"))).all()
    out: list[CvReview] = []
    for row in rows:
        try:
            out.append(CvReview.model_validate(row.value))
        except ValueError:
            continue
    return sorted(out, key=lambda r: r.created_at, reverse=True)


def kept_for(session: Session, version: str) -> CvReview | None:
    from .store import get_kv

    value = get_kv(session, f"{KEY}{version}")
    try:
        return CvReview.model_validate(value) if value else None
    except ValueError:
        return None


def review_state(session: Session, version: str) -> tuple[CvReview | None, bool]:
    """The review for this strength version; else the newest older one and `True` (stale); else none."""
    if (current := kept_for(session, version)) is not None:
        return current, False
    older = _kept(session)
    return (older[0], True) if older else (None, False)


def _keep(session: Session, review: CvReview) -> None:
    from .store import set_kv

    set_kv(session, f"{KEY}{review.version}", review.model_dump(mode="json"))
    session.flush()
    for old in _kept(session)[KEEP:]:
        row = session.get(KvRow, (account_of(session), f"{KEY}{old.version}"))
        if row is not None:
            session.delete(row)


def _pct(share: float | None) -> str:
    return f"{round((share or 0) * 100)}%"


def review_input(strength: CvStrength) -> str:
    """The numbers as the prompt reads them, each written once, as the reply may repeat it. The
    search titles are the person's own; the gap terms are the posts' words, so they are data."""
    s = strength
    strong = round((s.strong_share or 0) * s.jobs)
    lines = [
        f"WERA's review of the CV against {s.jobs} jobs its searches scored in the last {s.window_days} days.",
        f"Average fit: {s.score:.1f} out of 10.",
        f"Strong matches (fit {s.strong_at:g} or more): {_pct(s.strong_share)} of the jobs ({strong} of {s.jobs}).",
    ]
    if s.previous_score is not None and s.score is not None:
        way = "up" if s.score > s.previous_score else "down" if s.score < s.previous_score else "level"
        lines.append(f"Trend: {way} from {s.previous_score:.1f} on the previous version of the CV.")
    lines.append("Parts of the fit, out of 10:")
    lines += [f"- {p.label}: {p.score:.1f}" + (" (weakest)" if p.weakest else "") for p in s.parts]
    if s.searches:
        lines.append("By search title:")
        lines += [f"- {x.title}: {x.jobs} jobs, average {x.score:.1f}, {_pct(x.strong_share)} strong matches" for x in s.searches]
    out = "\n".join(lines)
    if s.gaps:
        said = {"quick_win": "on the CV in a line, not in the skills list", "missing": "not on the CV"}
        gaps = "\n".join(f"- {g.term}: asked by {g.jobs} jobs; {said[g.status]}" for g in s.gaps)
        out += "\n\n" + untrusted("Skills the jobs ask for that the CV's skills list doesn't show", gaps)
    return out


def _vocabulary(session: Session, cv: MasterCV | None) -> list[str]:
    """What counts as naming a skill: the scored posts' keywords, the CV's skills, the common tech
    the citation guard watches for and WERA's synonym groups."""
    from ..domain.guard import COMMON_TECH
    from ..domain.vocab import SYNONYMS

    terms: list[str] = [*COMMON_TECH, *SYNONYMS]
    if cv is not None:
        terms += [t for sk in cv.skills for t in [sk.name, *(sk.aliases or [])]]
    for evidence in session.scalars(select(FitReportRow.evidence)):
        terms += [str(k.get("term") or "") for k in (evidence or {}).get("keywords") or []]
    return [t.strip() for t in dict.fromkeys(terms) if t.strip()]


def _model(session: Session) -> str:
    calls = [c for c in session.info.get(PENDING, []) if c.get("task") == TASK and c.get("ok")]
    return str(calls[-1]["model"] if calls else "unknown")[:128]


def write_review(
    session: Session, strength: CvStrength, now: int, force: bool = False, *, cv: MasterCV | None = None
) -> CvReview:
    """`POST /cv/strength/review`: the review for this strength version — the kept one unless
    `force`, else written now with one `cv.review` call and kept. With no scored jobs there is
    nothing to review: said in code, no call, nothing kept. Raises the gateway's `ApiError`s
    (budget, key, a bad reply) unchanged."""
    if strength.jobs == 0 or strength.score is None:
        return CvReview(
            text="Run a search and WERA will review your CV against what it finds.",
            version=strength.version,
            model="none",
            created_at=iso(now),
        )
    if not force and (current := kept_for(session, strength.version)) is not None:
        return current
    text = review_input(strength)
    weakest = next((p for p in strength.parts if p.weakest), None)
    allowed = [*(g.term for g in strength.gaps), *(p.label for p in strength.parts), *(x.title for x in strength.searches)]
    reply = structured(
        session,
        TASK,
        CvReviewReply,
        {"strength": text},
        context={
            "input": text,
            "allowed": allowed,
            "vocabulary": _vocabulary(session, cv),
            # For the demo responder only (DEMO-02); the real path never reads these.
            "demo": {
                "score": f"{strength.score:.1f}",
                "weakest": weakest.label if weakest else None,
                "weakest_score": f"{weakest.score:.1f}" if weakest else None,
                "gap": strength.gaps[0].term if strength.gaps else None,
            },
        },
    )
    review = CvReview(text=reply.text, version=strength.version, model=_model(session), created_at=iso(now))
    _keep(session, review)
    return review


def for_store(s: Any) -> CvStrength:
    """`GET /cv/strength` from a `Store`."""
    return with_review(s.s, s.cv(), s.get_profile(), s.now)

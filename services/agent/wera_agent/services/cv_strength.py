"""CV strength (4 Dec, M9): the master CV reviewed against every job the person's searches scored.

The user: "this service is going to be acting as a reviewer comparing the CV against what the
industry is looking for … so at a glance one knows what's wrong with their CV." So the master CV
editor opens on one number — the mean fit of every scored job in the window — and what it is made
of: the four fit parts with the weakest marked, how each search title does, and the gaps Upskills
already lists. Then, on a click, Luna puts that into two or three sentences.

**Code measures, the model only words it.** Every number is arithmetic over the stored fit reports:
* **Which jobs count** is Upskills' rule (`upskills._counts`): scored, first seen in the window, not
  hidden as not a posting or a duplicate, and — after a CV import — scored for the new CV. 6 Dec
  (M22): and scored against this CV (`fit.scored_for_cv`); the rest are `stale_jobs`, waiting for
  the re-score a save starts, and stand in only while no job has a current score (`from_previous`).
* **The totals are the Jobs screen's own**: `scoring.fit_total` with the account's weights and the
  job's freshness, capped when the score could only be rough (`scoring.rough_only`'s rule).
* **A strong match** is the Jobs screen's "good" band and above (`STRONG_AT`, `lib/scoring.ts`
  `scoreBand`), and never a rough-only score — the screen marks those amber, not good.
* **Searches**: WERA doesn't record which query found a job (`Job.found_by` names the run, not the
  title), so each job joins the profile title its own title is most like
  (`dedupe.title_similarity_sorted`, at least `TITLE_MATCH`, or every word of the target in it).
  Only the profile's current titles; a job like none of them is in the totals, not in a search.
* **Gaps** are Upskills' report: quick wins first (at most `WINS_FIRST`), then its gaps by weight.
* **The trend** compares with the CV a save replaced: its mean as kept at the save
  (`remember_previous`), else the jobs still scored against the previous version, when at least
  `PREVIOUS_MIN` are.

One query reads the fit reports with their jobs (`build`); the Upskills report reads its own, a
fixed number however many jobs there are.

**The review** (`write_review`, task `cv.review`) is kept per strength `version` in kv
`cv_review:<version>`, like the Upskills summary: showing it again costs nothing, and a newer
version shows the last one as stale until the person asks for a rewrite.

**The reasons** (6 Dec, M25, `reasons_of`) are counted in code over the same jobs, so the review
can tie each fix to a number rather than to general advice: years of experience asked beyond what
the CV's dated roles cover, right to work without sponsorship, vetting, a level above the profile's,
a degree above the CV's, and jobs scored from a summary only. Each is kept only when at least a
tenth of the jobs give it (`REASON_FLOOR`); the review is a one-sentence diagnosis and at most three
numbered fixes, each tied to one of them or to a gap.
"""

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from ..clock import iso
from ..db.models import FitReportRow, JobRow, KvRow
from ..db.session import account_of
from ..domain import degrees, description
from ..domain.dates import ym_bounds
from ..domain.dedupe import normalise_title, title_similarity_sorted
from ..domain.scoring import fit_total, freshness_score
from ..llm.gateway import PENDING, structured
from ..llm.prompts import untrusted
from ..schemas.cv import MasterCV
from ..schemas.cv_strength import CvReview, CvStrength, ReviewFix, StrengthGap, StrengthPart, StrengthReason, StrengthSearch
from ..schemas.jobs import EducationAsk, FitEvidence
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
# 6 Dec (M22): the strength of the CV a save replaced, kept for the trend (`remember_previous`).
PREVIOUS_KEY = "cv_strength_previous"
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
# 6 Dec (M25): what the review's input shows of the CV — enough roles for a fix to name the one to
# change, and a quick win's line cut short — and the area a fix about the skills list names.
ROLES = 6
LINE_LIMIT = 140
SKILLS_AREA = "Skills"
_DEGREE_SHOWN = {"none": "none shown", "bachelor": "a bachelor's", "master": "a master's", "phd": "a PhD"}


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
    # 6 Dec (M22): scored against this CV (`fit.scored_for_cv`, the re-score's own test). A report
    # from before the last edit that moved the scorer's fingerprint isn't, until it is re-scored.
    current: bool = True


def _scored(session: Session, cv: MasterCV, *, now: int, days: int) -> list[Scored]:
    """Every counted job's total, in one query (fit reports joined to their jobs), each marked
    `current` or not against this CV."""
    from ..nodes.fit import scored_for_cv, scoring_fingerprint

    window, cutoff = now - days * upskills.DAY_MS, upskills.cutoff_of(session)
    weights = upskills._weights(session)
    fingerprint = scoring_fingerprint(cv)
    out: list[Scored] = []
    rows = session.execute(
        select(FitReportRow.evidence, JobRow, FitReportRow.created_at, FitReportRow.cv_version, FitReportRow.cv_hash).join(
            JobRow, JobRow.id == FitReportRow.job_id
        )
    ).all()
    for evidence, job, created_at, scored_for, cv_hash in rows:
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
                current=scored_for_cv(cv_hash, scored_for, cv_hash=fingerprint, cv_version=cv.version),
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
    # 6 Dec (M25): with their shares and a quick win's line, for the review's prompt.
    wins = [
        StrengthGap(term=w.term, jobs=w.jobs, status="quick_win", share=w.share, line=w.line or None)
        for w in report.quick_wins
        if w.jobs > 0
    ]
    missing = [
        StrengthGap(term=u.term, jobs=u.jobs, status="missing", share=u.share, required_share=u.required_share)
        for u in report.missing
        if u.jobs > 0
    ]
    out: list[StrengthGap] = []
    for g in [*wins[:WINS_FIRST], *missing, *wins[WINS_FIRST:]]:
        if len(out) < top and g.term.lower() not in {o.term.lower() for o in out}:
            out.append(g)
    return out


# ---- the reasons (6 Dec, M25) ----

# A reason is kept when at least this share of the jobs give it: fewer is an exception, not a cause.
REASON_FLOOR = 0.1
# The years asked, grouped as a recruiter reads them; a reason's label starts at its band.
YEAR_BANDS = (1, 3, 5)  # 1–2, 3–4, 5+
# "7+ years", "2 to 6 years", "at least 3 years": the first number is the least the post asks.
_YEARS_ASKED = re.compile(r"(\d{1,2})\s*\+?\s*(?:(?:-|–|to)\s*\d{1,2}\s*\+?\s*)?years?\b", re.I)
# A visa fact that limits who can apply ("We are unable to offer visa sponsorship", "You must have
# the right to work in the UK"), not one that offers sponsorship ("Visa sponsorship: available").
_RESTRICTS = re.compile(
    r"\b(?:no|not|unable|cannot|won['’]?t|will not|without|must|requires?|required|need|only|eligible)\b|n['’]t\b|right to work",
    re.I,
)
# Profile levels in order; the entry levels are one level, as the strategist's queries treat them.
_LEVEL = {"intern": 0, "graduate": 1, "junior": 1, "entry": 1, "mid": 2, "senior": 3, "lead": 4, "principal": 5}
_DEGREE = {"bachelor": "bachelor's degree", "master": "master's degree", "phd": "PhD"}


def _month(ym: str) -> int:
    return int(ym[:4]) * 12 + int(ym[5:7]) - 1


def cv_years(cv: MasterCV, now: int) -> float:
    """The years of work the CV's experience covers, to a tenth: each role from its start month to
    its end month ("present" is this month), roles that overlap counted once. A role with a date
    WERA can't read is left out — there is nothing in it to add up."""
    today = datetime.fromtimestamp(now / 1000, tz=UTC)
    this_month = today.year * 12 + today.month - 1
    spans: list[tuple[int, int]] = []
    for role in cv.experience:
        start, end = ym_bounds(role.start), ym_bounds(role.end, end=True)
        if start is None or (end is None and role.end != "present"):
            continue
        first, last = _month(start), this_month if end is None else _month(end)
        if last >= first:
            spans.append((first, last + 1))
    months, reach = 0, 0
    for first, after in sorted(spans):
        first = max(first, reach)
        if after > first:
            months += after - first
        reach = max(reach, after)
    return round(months / 12, 1)


def years_asked(value: str) -> int | None:
    """The least number of years an Experience fact asks for; None when it names none (or 0)."""
    m = _YEARS_ASKED.search(value or "")
    return (int(m.group(1)) or None) if m else None


def _facts(data: dict[str, Any], title: str, company: str) -> dict[str, str]:
    """A job's key facts by label — the stored description view's, else laid out now."""
    view = data.get("descriptionView") or {}
    facts = view.get("facts")
    if facts is None:
        described = description.describe(data.get("descriptionMd"), title=title, company=company)
        facts = [f.model_dump() for f in described.facts] if described else []
    return {str(f.get("label")): str(f.get("value") or "") for f in facts}


def reasons_of(session: Session, cv: MasterCV, profile: SearchProfile, jobs: list[Scored], *, now: int) -> list[StrengthReason]:
    """What holds the CV back, counted over the jobs strength counts — one query for their posts'
    facts and degree asks, however many there are. Each reason's `jobs` is a count of jobs; one
    under `REASON_FLOOR` of them is left out. Most jobs first.

    * **years**: the Experience fact's least years (`description`'s regex) above the CV's
      (`cv_years`), labelled from the band the fewest asked falls in — never below a year more
      than the CV shows, so "3+ years" is true of every job it counts.
    * **right_to_work**: a Visa fact that limits who can apply (`_RESTRICTS`).
    * **vetting**: a Vetting or Clearance fact.
    * **seniority**: the job's level above the profile's highest (`_LEVEL`).
    * **degree**: the post's degree ask above the CV's level (`degrees.meets` "level_gap").
    * **rough**: scored from a summary, so capped (`scoring.rough_only`) — not the CV's doing, but
      it explains a low number."""
    if not jobs:
        return []
    rows = session.execute(
        select(JobRow.title, JobRow.company, JobRow.data, FitReportRow.evidence)
        .join(FitReportRow, and_(FitReportRow.job_id == JobRow.id, FitReportRow.user_id == JobRow.user_id))
        .where(JobRow.id.in_({j.job_id for j in jobs}))
    ).all()
    own_years = cv_years(cv, now)
    top = max(profile.seniority, key=lambda lv: _LEVEL.get(lv, -1), default=None)
    asked: list[int] = []
    visa = vetting = senior = 0
    levels: list[str] = []
    for title, company, data, evidence in rows:
        data = data or {}
        facts = _facts(data, title, company)
        if (n := years_asked(facts.get("Experience", ""))) is not None and n > own_years:
            asked.append(n)
        visa += bool(_RESTRICTS.search(facts.get("Visa", "")))
        vetting += "Vetting" in facts or "Clearance" in facts
        level = data.get("seniority")
        senior += top is not None and level in _LEVEL and _LEVEL[level] > _LEVEL.get(top, 99)
        if ask := (evidence or {}).get("education"):
            try:
                ask = EducationAsk.model_validate(ask)
            except ValueError:
                continue
            if degrees.meets(ask, cv) == "level_gap":
                levels.append(ask.level)
    found: list[StrengthReason] = []
    if asked:
        band = max(b for b in YEAR_BANDS if b <= min(asked))  # `years_asked` is never under 1
        found.append(StrengthReason(kind="years", label=f"{max(band, int(own_years) + 1)}+ years of experience", jobs=len(asked)))
    found.append(StrengthReason(kind="right_to_work", label="The right to work, with no visa sponsorship", jobs=visa))
    found.append(StrengthReason(kind="vetting", label="Security vetting or clearance", jobs=vetting))
    if top is not None:
        found.append(StrengthReason(kind="seniority", label=f"A level above {top}", jobs=senior))
    if levels:
        lowest = min(levels, key=lambda lv: degrees.RANK[lv])
        label = f"A {_DEGREE[lowest]}" + ("" if lowest == "phd" else " or higher")
        found.append(StrengthReason(kind="degree", label=label, jobs=len(levels)))
    found.append(StrengthReason(kind="rough", label="Scored from a summary, not the full ad", jobs=sum(j.rough for j in jobs)))
    kept = [r for r in found if r.jobs > 0 and r.jobs >= REASON_FLOOR * len(jobs)]
    return sorted(kept, key=lambda r: -r.jobs)


def _version(cv: MasterCV, jobs: list[Scored], gaps: list[StrengthGap], titles: list[str], stale: int = 0) -> str:
    # 6 Dec (M22): with the jobs still to re-score, so each re-score that lands moves the version
    # and a review kept for the numbers before it reads as stale.
    parts = [cv.version, len(jobs), round(sum(j.total for j in jobs), 1), [g.term for g in gaps], titles, stale]
    return hashlib.sha1(repr(parts).encode()).hexdigest()[:16]


def _run_active(session: Session) -> bool:
    """Whether a run is going for this account (`intake_runs`, as the Jobs screen reads it): a
    re-score, or a search, which scores what is waiting first (`judge`)."""
    from sqlalchemy import func

    from ..db.models import IntakeRunRow

    return bool(session.scalar(select(func.count()).select_from(IntakeRunRow).where(IntakeRunRow.status == "running")))


def remember_previous(session: Session, cv: MasterCV, *, now: int) -> None:
    """Kept by `Store.put_cv` before a save that moves the scorer's fingerprint (6 Dec, M22): this
    CV's mean over the jobs scored against it, in kv `PREVIOUS_KEY`. A re-score rewrites each
    report in place, so once every job is re-scored no report of the old CV is left to read the
    trend from. Nothing is kept with fewer than `PREVIOUS_MIN` current jobs (two saves before any
    re-score lands): the last one kept still stands."""
    from .store import set_kv

    jobs = [j for j in _scored(session, cv, now=now, days=WINDOW_DAYS) if j.current]
    if len(jobs) >= PREVIOUS_MIN:
        set_kv(session, PREVIOUS_KEY, {"cvVersion": cv.version, "score": _mean([j.total for j in jobs]), "jobs": len(jobs)})


def _previous(session: Session, cv: MasterCV, stale: list[Scored]) -> tuple[float, int] | None:
    """The trend's other end: the mean kept when the CV was last saved over (`remember_previous`),
    else the newest earlier version's reports not yet re-scored, when at least `PREVIOUS_MIN` are."""
    from .store import get_kv

    kept = get_kv(session, PREVIOUS_KEY)
    if isinstance(kept, dict) and isinstance(kept.get("cvVersion"), int) and kept["cvVersion"] < cv.version:
        try:
            return float(kept["score"]), int(kept["cvVersion"])
        except (KeyError, TypeError, ValueError):
            pass
    earlier = [j.cv_version for j in stale if j.cv_version is not None and j.cv_version < cv.version]
    if earlier:
        previous = max(earlier)
        before = [j.total for j in stale if j.cv_version == previous]
        if len(before) >= PREVIOUS_MIN:
            return _mean(before), previous
    return None


def _measure(
    session: Session, cv: MasterCV, profile: SearchProfile, *, now: int, window_days: int
) -> tuple[CvStrength, list[Scored]]:
    # 6 Dec (M22): only the jobs scored against this CV count. Every report was averaged in before,
    # so an edit's added skill moved the number by however few jobs the re-score had reached. Until
    # one lands, the old numbers stand in, marked `from_previous`.
    scored = _scored(session, cv, now=now, days=window_days)
    current = [j for j in scored if j.current]
    stale = [j for j in scored if not j.current]
    jobs = current or scored
    titles = list(profile.titles)
    report = upskills.report(session, cv, now=now, days=window_days, titles=titles)
    gaps = gaps_of(report)
    out = CvStrength(
        version=_version(cv, jobs, gaps, titles, len(stale)),
        cv_version=cv.version,
        window_days=window_days,
        jobs=len(jobs),
        strong_at=STRONG_AT,
        stale_jobs=len(stale),
        from_previous=bool(scored) and not current,
    )
    out.rescoring = bool(stale) and _run_active(session)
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
    out.reasons = reasons_of(session, cv, profile, jobs, now=now)  # 6 Dec (M25)
    # The trend: against the CV this one replaced (`_previous`). None while the numbers are still
    # that CV's own (`from_previous`): a trend against itself says nothing.
    if not out.from_previous and (previous := _previous(session, cv, stale)) is not None:
        out.previous_score, out.previous_cv_version = previous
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


def areas_of(strength: CvStrength) -> list[str]:
    """What a fix's `area` may be (6 Dec, M25): a part of the fit, a search, or the skills list."""
    return [*(p.label for p in strength.parts), *(f"Search: {x.title}" for x in strength.searches), SKILLS_AREA]


def _clip(text: str, limit: int = LINE_LIMIT) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def _gap_line(g: StrengthGap, jobs: int) -> str:
    asked = f"asked by {g.jobs} of the {jobs} jobs" + (f" ({_pct(g.share)})" if g.share is not None else "")
    if g.status == "missing":
        required = f", required by {_pct(g.required_share)} of those asking" if g.required_share is not None else ""
        return f"- {g.term}: {asked}{required}; not on the CV"
    line = f' — the line: "{_clip(g.line)}"' if g.line else ""
    return f"- {g.term}: {asked}; on the CV in a line, not in the skills list{line}"


def review_input(strength: CvStrength, cv: MasterCV | None = None, now: int | None = None) -> str:
    """The numbers as the prompt reads them, each written once, as the reply may repeat it. The
    search titles are the person's own; the gap terms are the posts' words, so they are data.

    6 Dec (M25): with the reasons code counted ("label: N of M jobs"), the CV's dated years, highest
    degree and roles (so a fix can name the role to change), the areas a fix may name, each search's
    best job and each gap's shares. Every number the reply may use is here, as `CvReviewReply`
    refuses any other; the best jobs' titles are the posts' words, so they go in as data too, and a
    quick win's CV line goes beside its term there."""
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
    if s.reasons:
        lines.append(
            f"Reasons WERA counted, of the {s.jobs} jobs (each given by at least a tenth of them; years of "
            "experience only where a job asks for more than the CV shows):"
        )
        capped = " (a capped score, not something the CV can fix)"
        lines += [f"- {r.label}: {r.jobs} of {s.jobs} jobs" + (capped if r.kind == "rough" else "") for r in s.reasons]
    if cv is not None:
        lines.append("The CV:")
        if now is not None:
            years = cv_years(cv, now)
            lines.append(f"- About {years:g} years of dated work experience." if years else "- No dated work experience.")
        lines.append(f"- Highest degree: {_DEGREE_SHOWN.get(degrees.cv_level(cv), 'none shown')}.")
        roles = [f"  - {r.title}, {r.org}, {r.start or 'undated'} to {r.end or 'undated'}" for r in cv.experience[:ROLES]]
        if roles:
            lines += ["- Roles, as the CV lists them:", *roles]
    lines.append("Areas a fix may name: " + "; ".join(areas_of(s)) + ".")
    out = "\n".join(lines)
    best = [
        f"- {x.title}: {x.best_job_title}, fit {x.best_score:.1f}"
        for x in s.searches
        if x.best_job_title and x.best_score is not None
    ]
    if best:
        out += "\n\n" + untrusted("Each search's best-scoring job, titled as the post titles it", "\n".join(best))
    if s.gaps:
        gaps = "\n".join(_gap_line(g, s.jobs) for g in s.gaps)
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
    text = review_input(strength, cv, now)
    weakest = next((p for p in strength.parts if p.weakest), None)
    best = [x.best_job_title for x in strength.searches if x.best_job_title]
    allowed = [
        *(g.term for g in strength.gaps),
        *(p.label for p in strength.parts),
        *(x.title for x in strength.searches),
        *(r.label for r in strength.reasons),
        *best,
        SKILLS_AREA,
    ]
    worst = min(strength.searches, key=lambda x: (x.score, x.title), default=None)
    reason = next((r for r in strength.reasons if r.kind != "rough"), None)
    gap = strength.gaps[0] if strength.gaps else None
    reply = structured(
        session,
        TASK,
        CvReviewReply,
        {"strength": text},
        context={
            "input": text,
            "allowed": allowed,
            "vocabulary": _vocabulary(session, cv),
            "areas": areas_of(strength),
            "terms": [g.term for g in strength.gaps],
            # For the demo responder only (DEMO-02); the real path never reads these.
            "demo": {
                "score": f"{strength.score:.1f}",
                "jobs": strength.jobs,
                "weakest": weakest.label if weakest else None,
                "weakest_score": f"{weakest.score:.1f}" if weakest else None,
                "reason": {"kind": reason.kind, "label": reason.label, "jobs": reason.jobs} if reason else None,
                "gap": {"term": gap.term, "jobs": gap.jobs, "status": gap.status} if gap else None,
                "search": {"title": worst.title, "score": f"{worst.score:.1f}", "jobs": worst.jobs} if worst else None,
            },
        },
    )
    review = CvReview(
        text=review_text(reply.diagnosis, reply.fixes),
        diagnosis=reply.diagnosis,
        fixes=reply.fixes,
        version=strength.version,
        model=_model(session),
        created_at=iso(now),
    )
    _keep(session, review)
    return review


def review_text(diagnosis: str, fixes: list[ReviewFix]) -> str:
    """The diagnosis and the numbered fixes as one paragraph: `CvReview.text`, for readers of the
    4 Dec shape that know only the text."""
    return " ".join([diagnosis, *(f"{i}. {f.area}: {f.reason} {f.action}" for i, f in enumerate(fixes, 1))])


def for_store(s: Any) -> CvStrength:
    """`GET /cv/strength` from a `Store`."""
    return with_review(s.s, s.cv(), s.get_profile(), s.now)

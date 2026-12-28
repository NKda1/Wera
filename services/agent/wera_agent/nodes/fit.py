"""Fit scoring, and the cache that stops WERA paying for it twice (MATCH-04, COST-04).

The scoring tier returns four sub-scores with evidence; the total is computed in code from the
person's own weights, so changing a weight re-ranks instantly and costs nothing (§8.2). A model
never sees a total and never produces one.

A score is cached against three things, because any of them changing makes the old score wrong:
the job's own content, the CV version it was judged against, and the model that judged it. Get
that key wrong in either direction and WERA either re-scores the same job every morning or
shows a stale score for a CV the person has since rewritten.
"""

import hashlib
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import ContextVar
from typing import NamedTuple

import logfire
from sqlalchemy.orm import Session

from ..clock import iso
from ..config import wera
from ..db.models import FitReportRow
from ..db.session import owned, transaction
from ..domain.degrees import looks_like_degree
from ..domain.scoring import build_fit_report, rough_only
from ..domain.vocab import in_post, text_has_term
from ..errors import ApiError
from ..llm.gateway import structured
from ..llm.prompts import cv_text, untrusted
from ..schemas.cv import MasterCV
from ..schemas.jobs import EducationAsk, FitEvidence, FitReport, FitWeights, Job, JobKeyword
from ..schemas.llm_outputs import CULTURE_LIMIT, KEYWORD_LIMIT, FitScoreOutput, KeywordList
from ..settings import get_settings
from ..tenancy import carried

# The scoring rubric's version (MATCH-04). Bump it when `FIT_SCORE` changes what a score means, and
# every stored score is re-scored by the next rescore run — keywords are still reused, since what a
# post asks for doesn't change with the rubric. 2026-11-16: location left `eligibility`.
RUBRIC = "2026-11-18"  # 18 Nov: skill levels reach the scorer (MATCH-04)

# 4 Dec (M10): the version of what `keywords.extract` returns, stored beside the evidence as
# `extract` (`save_evidence`). Keywords from an older version are not reused (`known_keywords`), so
# a job is read again on its next score — not all at once, and without re-scoring anything that
# is still current. 2: capabilities first, and a list of examples is one term with `any_of`.
# Evidence with no `extract` (before this, or seeded through `Store.save_job`) counts as 1.
EXTRACT_VERSION = 2

# 3 Dec: the scoring batch's call slots (`intake.judge`), one per database connection it may hold.
# `keywords.extract` doesn't read `fit.score`'s answer — it reads the ad — so a job's two calls can
# run at once, ~2.4 s and ~2.1 s, instead of one after the other. The extract runs beside the score
# only when a slot is free, in a transaction of its own; else after it in the job's own, as before.
# None (the default, and on SQLite or in the demo) is always one after the other.
CALL_SLOTS: ContextVar[threading.BoundedSemaphore | None] = ContextVar("fit_call_slots", default=None)


def job_hash(job: Job) -> str:
    """The parts of a job that could change its score. A new description is a new job to score;
    a new `lastSeen` is not."""
    seed = "\x1f".join(
        [
            job.title,
            job.company,
            job.location.raw,
            job.remote or "",
            job.description_md or "",
            job.description_status,
        ]
    )
    return hashlib.sha256(seed.encode()).hexdigest()[:32]


def scoring_fingerprint(cv: MasterCV) -> str:
    """What the scorer reads of the CV, with the rubric it reads it by (18 Nov).

    A score is stale when this changes, not when the CV version does: a save that changes no
    skill, bullet or level (a renamed alias, a note) keeps every score, and a level edit changes
    the one thing the scorer now reads. Built from `cv_text(home=False)`, which is what the prompt
    is given, so the two can't disagree.
    """
    return hashlib.sha256(f"{RUBRIC}\n{cv_text(cv, home=False)}".encode()).hexdigest()[:32]


def scored_for_cv(row_hash: str | None, row_version: int | None, *, cv_hash: str | None, cv_version: int) -> bool:
    """Whether a fit report was judged against this CV: by the scoring fingerprint when both sides
    have one, else by the CV version (18 Nov). The CV half of `cached_evidence`'s key, named on its
    own (6 Dec, M22) so CV strength counts exactly the scores a re-score would keep."""
    if cv_hash is not None and row_hash is not None:
        return row_hash == cv_hash
    return row_version == cv_version


# The tasks that score a job, one call per job: what the day's scoring limit counts (MATCH-05).
SCORE_TASKS = ("fit.score", "fit.rough")


def judge_for(session: Session, job: Job, scoring_model: str) -> tuple[str, str]:
    """The task and the model that score this job (7 Dec, M29).

    A rough-only job (MATCH-04: a job API's summary, or nothing) goes to `fit.rough` on the fast
    tier: its total is capped at `ROUGH_CAP` whatever it scores, and it was 24% of the jobs scored.
    Everything else is `fit.score` on the scoring tier, as before.
    """
    if rough_only(job):
        from ..db import state

        return "fit.rough", state.settings_data(session)["models"]["fast"]
    return "fit.score", scoring_model


def current_model(session: Session, job: Job, row_model: str | None, scoring_model: str) -> bool:
    """Whether a stored score's model is one today's routing would use for this job (7 Dec, M29).

    The scoring model always counts — a rough job scored on it before `fit.rough` existed is no
    less right for it. The fast model counts for a rough job, which `judge_for` sends there.
    """
    return row_model == scoring_model or row_model == judge_for(session, job, scoring_model)[1]


def score_is_current(session: Session, job: Job, *, cv_version: int, model: str, cv_hash: str | None = None) -> bool:
    """Whether a score already paid for is still the right score (COST-04, SCH-02).

    Judged by the CV's scoring fingerprint when both the score and the caller have one, else by
    the CV version — the rule for scores written before fingerprints existed (18 Nov). `model` is
    the scoring tier's; a rough job's score from the fast tier counts too (`current_model`).
    21 Dec: a yes or no of its own, so asking it (`jobs_needing_score`, on every Jobs read) no longer
    runs the keyword filter over each post, which was half a second on a 48-job list.
    """
    row = owned(session, FitReportRow, job.id)
    if row is None or not current_model(session, job, row.model, model):
        return False
    if not scored_for_cv(row.cv_hash, row.cv_version, cv_hash=cv_hash, cv_version=cv_version):
        return False
    return (row.job_hash or "") == job_hash(job) and current_rubric(row.evidence)


def cached_evidence(session: Session, job: Job, *, cv_version: int, model: str, cv_hash: str | None = None) -> FitEvidence | None:
    """A score already paid for, if it is still the right score (`score_is_current`)."""
    if not score_is_current(session, job, cv_version=cv_version, model=model, cv_hash=cv_hash):
        return None
    row = owned(session, FitReportRow, job.id)
    return with_posted_keywords(FitEvidence.model_validate(row.evidence), job)


def current_extract(evidence: dict) -> bool:
    """Whether stored evidence's keywords were read by today's `keywords.extract` (`EXTRACT_VERSION`)."""
    version = evidence.get("extract")
    return isinstance(version, int) and version >= EXTRACT_VERSION


def current_rubric(evidence: dict) -> bool:
    """Whether stored evidence was judged with today's rubric (`RUBRIC`)."""
    return evidence.get("rubric") == RUBRIC


def with_posted_keywords(evidence: FitEvidence, job: Job) -> FitEvidence:
    """Stored evidence with only the keywords its post contains (`vocab.in_post`).

    On read rather than by invalidating the cache: the sub-scores are still right, and a new cache
    key would have re-scored every job on the shortlist to fix a list that code can fix for free.
    """
    evidence.keywords = in_post(evidence.keywords, job.description_md)
    evidence.culture = [c for c in evidence.culture if job.description_md and text_has_term(job.description_md, c)]
    return evidence


def save_evidence(
    session: Session, job: Job, evidence: FitEvidence, *, cv_version: int, now: int, cv_hash: str | None = None
) -> None:
    row = owned(session, FitReportRow, job.id)
    data = evidence.model_dump(mode="json")
    # 4 Dec (M10): the keywords here are always today's extraction — `known_keywords` hands back
    # only current ones — so the evidence is stamped with today's version. Not a `FitEvidence`
    # field: nothing reads it but the reuse check, and the API never shows it.
    data["extract"] = EXTRACT_VERSION
    if row is None:
        session.add(
            FitReportRow(
                job_id=job.id,
                evidence=data,
                model=evidence.model,
                cv_version=cv_version,
                cv_hash=cv_hash,
                job_hash=job_hash(job),
                created_at=iso(now),
            )
        )
    else:
        row.evidence, row.model, row.cv_version, row.job_hash = data, evidence.model, cv_version, job_hash(job)
        row.cv_hash = cv_hash
    session.flush()


def _job_block(job: Job, *, limit: int | None = None) -> str:
    """The job as the model sees it: WERA's own facts, then the ad itself as data (§9.3).

    `limit` cuts the ad to its first characters, as the writing prompts do (`tailor`): the job is
    the first part, the tail is benefits and legal. The score passes it; `keywords.extract` reads
    the whole ad, because every term it returns is checked against the whole post."""
    header = f"Job: {job.title} at {job.company} ({job.location.raw}); remote mode: {job.remote or 'not stated'}"
    description = (job.description_md or "")[:limit] if limit else job.description_md
    return f"{header}\n{untrusted('job post', description or '(no description available)')}"


class PostAsks(NamedTuple):
    """What a post asks for, as `keywords.extract` reads it: the checkable keywords, its culture
    words, and the degree it asks for (UPSK-05)."""

    keywords: list[JobKeyword]
    culture: list[str]
    education: EducationAsk | None = None


def keywords_for(session: Session, job: Job, cv: MasterCV) -> PostAsks:
    """ATSC-01: what the ad asks for, on the fast tier — the checkable keywords, its culture, and
    the degree it asks for.

    Split here and nowhere else, so that every reader of `FitEvidence.keywords` gets only terms a
    CV can name: the coverage denominator, the skills line and the citation guard all read that
    list, and none of them should ever see "ownership" — or "Bachelor's degree", which is an
    education requirement (`domain.degrees`), not a skill.
    """
    out = structured(
        session,
        "keywords.extract",
        KeywordList,
        {"job": _job_block(job)},
        # The post itself, not `_job_block`: WERA's own header line would let a keyword through
        # on the strength of the job title it wrote, which is not the post asking for it.
        context={"cv": cv, "post": job.description_md or ""},
    )
    checkable = [k for k in out.keywords if k.category != "soft_skill" and not looks_like_degree(k.term)]
    culture = [k.term for k in out.keywords if k.category == "soft_skill"]
    keywords = [
        # 4 Dec (M10): a grouped ask keeps its alternatives, which ATS matching and backing read.
        JobKeyword(term=k.term, weight=k.weight, category=k.category, any_of=k.any_of)
        for k in checkable[:KEYWORD_LIMIT]
    ]
    return PostAsks(keywords, culture[:CULTURE_LIMIT], out.education)


def known_keywords(session: Session, job: Job) -> PostAsks | None:
    """The keywords a fit report already holds for this very post, when it has any.

    What a post asks for is a fact about the post: `keywords.extract` reads the ad alone (the CV
    rides along only as validation context, and the validator checks against the post). So a
    re-score after a CV edit, or with another model, reuses them instead of paying to read the ad
    again — the old report's `job_hash` says whether the ad is the one it read.

    4 Dec (M10): and only when they were read by today's extraction (`EXTRACT_VERSION`). Keywords
    read before vendor lists were grouped are the post read wrongly, and reusing them would keep
    reporting "Anthropic, OpenAI, Google…" as six gaps for as long as the post stays up.
    """
    row = owned(session, FitReportRow, job.id)
    if row is None or (row.job_hash or "") != job_hash(job):
        return None
    if not current_extract(row.evidence):
        logfire.info("Keywords for {job_id} read again: extracted before version {v}", job_id=job.id, v=EXTRACT_VERSION)
        return None
    stored = FitEvidence.model_validate(row.evidence)
    if not stored.keywords:
        return None
    logfire.info("Keywords for {job_id} reused from its last report", job_id=job.id)
    return PostAsks(in_post(stored.keywords, job.description_md), stored.culture, stored.education)


def refresh_keywords(session: Session, job: Job, cv: MasterCV) -> bool:
    """4 Dec (M10): a fit report whose keywords were read before today's extraction gets them read
    again — one `keywords.extract` call on the fast tier — and keeps its sub-scores, which judged
    the CV, not the keyword list. For a pack about to be redrafted (`Store.refresh_keywords`).
    False when the keywords are current, or there is no report or no ad to read."""
    row = owned(session, FitReportRow, job.id)
    if row is None or current_extract(row.evidence or {}) or not job.description_md:
        return False
    asks = keywords_for(session, job, cv)
    row.evidence = {
        **row.evidence,
        "keywords": [k.model_dump(mode="json") for k in asks.keywords],
        "culture": asks.culture,
        "education": asks.education.model_dump(mode="json") if asks.education else None,
        "extract": EXTRACT_VERSION,
    }
    logfire.info("Keywords for {job_id} read again before a redraft", job_id=job.id)
    return True


def score(session: Session, job: Job, cv: MasterCV, *, model: str) -> FitEvidence:
    """One job, judged by the scoring tier — or the fast tier, for a rough-only job (`judge_for`).
    The total is not asked for and not accepted.

    What the post asks for (`keywords_for`) is read beside the score when a call slot is free
    (`CALL_SLOTS`, 3 Dec). Either way each call checks the weekly budget before it is sent and
    records its own `llm_calls` row, and a failure of either fails the job as it did in series —
    the score's first, as the score was asked first."""
    task, model = judge_for(session, job, model)
    asks = known_keywords(session, job)
    beside = _keywords_beside(session, job, cv) if asks is None and job.description_md else None
    try:
        verdict = structured(
            session,
            task,
            FitScoreOutput,
            # 7 Dec (M29): the ad to `job_description_limit`, as the writing prompts have it — the
            # longest scored ads ran to 18,800 characters, a tenth of them past 7,700.
            {"cv": cv_text(cv, home=False), "job": _job_block(job, limit=wera().job_description_limit)},
            context={"cv": cv},
        )
    except BaseException:
        if beside is not None:
            # Finished before the job is: nothing of a failed job is left running behind it. Its
            # own result is dropped — the score's failure is the job's.
            beside.exception()
        raise
    if asks is None:
        if beside is not None:
            asks = beside.result()  # raises its `ApiError`, as the call in series would have
        else:
            asks = keywords_for(session, job, cv) if job.description_md else PostAsks([], [])
    return FitEvidence(
        core=verdict.core,
        adjacent=verdict.adjacent,
        experience=verdict.experience,
        eligibility=verdict.eligibility,
        reason=verdict.reason,
        job_quote=verdict.job_quote,
        cv_bullet_ids=verdict.cv_bullet_ids,
        keywords=asks.keywords,
        culture=asks.culture,
        education=asks.education,
        model=model,
        rubric=RUBRIC,
    )


def _keywords_beside(session: Session, job: Job, cv: MasterCV) -> "Future[PostAsks] | None":
    """`keywords_for` on a thread of its own, in its own transaction, when a slot is free (3 Dec).

    Never waits for a slot: the job's own call already holds one, and waiting for a second while
    holding the first is how a full batch deadlocks. None means "read them after the score"."""
    slots = CALL_SLOTS.get()
    if slots is None or not _beside_allowed(session):
        return None
    if not slots.acquire(blocking=False):
        return None

    def own() -> PostAsks:
        try:
            with transaction() as s:
                return keywords_for(s, job, cv)
        finally:
            slots.release()

    try:
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="keywords")
        # `carried`: the account's context, so its `llm_calls` row is the account's (2 Dec).
        future = pool.submit(carried(own))
    except BaseException:
        slots.release()
        raise
    pool.shutdown(wait=False)
    return future


def _beside_allowed(session: Session) -> bool:
    """Not on SQLite, where a second writer waits on the first's lock — held here until the job's
    transaction ends, so the two would wait on each other — and not in the demo, which answers
    from code with no wait to overlap (as `tailor._in_parallel`)."""
    return session.get_bind().dialect.name != "sqlite" and not get_settings().wera_demo_mode


def evidence_for(
    session: Session, job: Job, cv: MasterCV, *, model: str, now: int
) -> tuple[FitEvidence | None, bool, str | None]:
    """The job's evidence, from the cache if it is still valid (COST-04).

    Returns `(evidence, scored_now, error_code)`. A job that couldn't be scored comes back with
    no evidence rather than a guess — it stays on the list unranked instead of claiming a fit.
    """
    fingerprint = scoring_fingerprint(cv)
    cached = cached_evidence(session, job, cv_version=cv.version, model=model, cv_hash=fingerprint)
    if cached is not None:
        return cached, False, None
    try:
        evidence = score(session, job, cv, model=model)
    except ApiError as exc:
        logfire.warn("Couldn't score {job_id}: {code}", job_id=job.id, code=exc.code)
        return None, False, exc.code
    save_evidence(session, job, evidence, cv_version=cv.version, now=now, cv_hash=fingerprint)
    return evidence, True, None


def report_for(job: Job, evidence: FitEvidence, weights: FitWeights, now: int) -> FitReport:
    """§8.2: the total, computed here and never by a model. A job with no description, or only
    a job API's summary of one (21 Nov), is `rough_only`, which caps its total — a title match is
    not a fit (`scoring.rough_only`)."""
    return build_fit_report(
        job.id,
        evidence,
        job.posted_at,
        rough_only(job),
        weights,
        now,
    )


def rank(scored: list[tuple[Job, FitReport]]) -> list[tuple[Job, FitReport]]:
    """Best first, then most recently posted. Plain Python — ranking is not a model's job."""
    return sorted(scored, key=lambda pair: (-pair[1].total, -(pair[1].freshness or 0), pair[0].title))

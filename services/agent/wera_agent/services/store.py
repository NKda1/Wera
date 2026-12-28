"""WERA's data and workflow behind the SPEC §9.1 routes: state machines (§7), Gate 1 and
Gate 2, intake runs, documents and settings, on the database.

The store owns the database state machine and is what the HTTP routes talk to. Drafting a pack
is the application graph's job (graphs/application.py): its nodes call the helpers under "what
the application graph's nodes call" below, so each transition has one implementation.

Demo intake runs advance with time (`_finish_run`); a real install runs the intake graph
instead, and that graph records its own figures.
"""

import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any, Literal
from urllib.parse import urlparse

import logfire
import yaml
from pydantic import ValidationError
from sqlalchemy import Boolean, bindparam, func, inspect, literal_column, not_, select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified, set_committed_value

from ..analytics_events import capture
from ..clock import iso, now_ms, parse_ms
from ..config import sites, wera
from ..db import state
from ..db.light import light_field
from ..db.models import (
    NEAR_MISS_SQL,
    ApplicationRow,
    ContactRow,
    CrawlCacheRow,
    DecisionRow,
    DocumentRow,
    FitReportRow,
    IntakeRunRow,
    JobRow,
    Json,
    KvRow,
    LlmCallRow,
    MasterCvRow,
    ProfileRow,
    SettingsRow,
    SkillNoteRow,
)
from ..db.session import account_of, owned
from ..domain import cv_build, cv_extract, dedupe, description, filters
from ..domain.applications import ALLOWED
from ..domain.cv_profile import build_profile
from ..domain.places import COUNTRIES
from ..domain.profile_diff import diff_lists, new_first, profile_diff
from ..domain.scoring import (
    PREVIEW_GOOD,
    PREVIEW_STRONG,
    build_fit_report,
    evergreen,
    js_round,
    liveness,
    possibly_closed,
    rough_only,
    urgency,
)
from ..domain.text import is_linkedin_url, title_case
from ..domain.vocab import cv_line_index, master_cv_text, text_has_term
from ..errors import ApiError, FullAdNeeded, validation_error
from ..graphs import preview_reads
from ..llm.demo import PackInput, guard_cv
from ..llm.gateway import structured
from ..llm.pricing import pending_calls, spent_this_week_usd
from ..llm.prompts import cv_text, profile_text, untrusted
from ..nodes import strategist
from ..nodes.fit import SCORE_TASKS
from ..pii import scrub_contacts
from ..schemas.api import (
    ApplicationPatchIn,
    DecisionIn,
    DocumentPatchIn,
    FoundCounts,
    JobsCleared,
    JobTranslationOut,
    NavCounts,
    PlaceOption,
    PreviewCutoffs,
    PreviewRead,
    PreviewsReadIn,
    ProfileProposalResult,
    ShortlistHead,
    ShortlistMeta,
    SiteOption,
    TestResult,
)
from ..schemas.applications import Application, ApplicationJob, ApplicationListItem, ApplicationWithJob, DraftProgress
from ..schemas.cv import Contact, ContactProposal, CvLine, CvProposal, MasterCV
from ..schemas.cv_file import CvFile, CvFileIn, CvFileState, CvIssue, CvPreview
from ..schemas.cv_profile import CvProfile
from ..schemas.jobs import Ats, FitEvidence, FitWeights, FoundBy, Job, ScoredJob, SubScore
from ..schemas.learning import Suggestion, SuggestionList
from ..schemas.llm_outputs import CvProfileOutput, ParsedCv, ProfileProposal
from ..schemas.pack import (
    AnswerItem,
    AtsReport,
    Cited,
    CompanyBrief,
    CoverLetter,
    CvItem,
    CvSection,
    JobAnalysis,
    OptimiseReport,
    Pack,
    TailoredCV,
)
from ..schemas.profile import ProfileChannels, SearchProfile, WhereChange
from ..schemas.runs import ChannelSummary, Estimate, IntakeRun, PreviewReadTally, RunError, RunIds, RunStep
from ..schemas.settings import DEFAULT_SEARCH_CRON, SecretsStatus, SettingsPatch, SettingsResponse
from ..schemas.strategy import PlannedQuery, TargetMatrix
from ..settings import get_settings, llm_provider_name
from ..sources import normalise
from ..sources.ats_feeds import careers_url
from ..sources.harvest import BATCH
from ..tenancy import PLATFORM, acting_for
from . import kill, learning, providers
from .accounts import is_admin
from .demo_data import DAY, MIN, first_run_seeds, fixture, seed_to_job
from .plans import Limits

# The order the graph drafts a pack in, which the review screen shows as progress (PERF-03).
# Must match the nodes in `graphs/application.py` and `schemas.applications.DraftStep`. An
# unrecognised step falls back to the first one (see `_draft`), so a step missing here shows the
# person a pack that went backwards.
DRAFT_ORDER = ("cv", "letter", "ats", "answers")
RUN_MS = {
    "board_search": 6000,
    "email_alert": 3500,
    "watchlist": 2500,
    "rescore": 4000,
    "score_more": 3000,
    "read_previews": 3000,
}
PACK_KINDS = ("cv", "letter", "ats", "answers")

# The two gates are what WERA promises, so they are counted as well as logged. Ids only:
# which jobs a person looks at is theirs (SPEC SEC-05).
GATE1_DECISIONS = logfire.metric_counter("wera.gate1.decisions", unit="1", description="Gate 1 decisions, by action")
GATE2_APPROVALS = logfire.metric_counter("wera.gate2.approvals", unit="1", description="Packs a person approved at Gate 2")
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sept", "Oct", "Nov", "Dec"]


# ---------------------------------------------------------------------------
# Row helpers


def _latest_ms(*stamps: str | None) -> int | None:
    """The most recent of some ISO stamps, ignoring the missing and the unreadable.

    `None` when none of them can be read, which callers must treat as "no evidence" rather than
    as "long ago" — the difference between those two is a job archived for having a bad date.
    """
    found = []
    for stamp in stamps:
        if not stamp:
            continue
        try:
            found.append(parse_ms(stamp))
        except (ValueError, TypeError):
            continue
    return max(found) if found else None


# When the job world was last reset: the daily scoring limit counts from here (`Store.scored_today`).
SCORE_WINDOW_KEY = "score_window_start"
# 3 Dec: when the account last imported a CV (`put_cv(replace=True)`), never moved by an edit.
# Upskills counts only what was scored or read since (`upskills.imported_at`). Set by hand for a
# CV imported before the stamp existed with `wera upskills mark-import --version N`.
CV_IMPORTED_KEY = "cv_imported_at"

# A Strategist plan that failed is not asked for again for this long (`Store.plan_recently_failed`).
PLAN_FAILED_KEY = "plan_failed"
PLAN_RETRY_MS = 6 * 60 * 60 * 1000
# 23 Nov (MATCH-04): when a summary-only job's ad was last looked for and not found, by job id; and
# whether a pack's current draft read only a summary, by application id.
FULL_AD_LOOKUP_KEY = "full_ad_lookup:"
FROM_SUMMARY_KEY = "from_summary:"


async def remeasure_packs() -> None:
    """After a CV save (6 Dec, M22): every drafted pack's ATS report measured again against the CV
    as saved (`Store.remeasure_ats`), on a worker thread in its own transaction. Never raises: a pack
    that won't measure keeps the report it had, and the save has already been answered."""
    import asyncio

    await asyncio.to_thread(_remeasure_packs)


def _remeasure_packs() -> None:
    from ..db.session import transaction

    try:
        with transaction() as session:
            moved = Store(session).remeasure_ats(apply=True)
    except Exception as err:  # the save stands; the next save or "Re-check" measures again
        logfire.warn("Couldn't re-measure the packs' ATS reports after a CV save: {err}", err=str(err))
        return
    if moved:
        logfire.info("Re-measured {count} pack(s)' ATS reports against the saved CV", count=len(moved))


async def _as_account(account: str, make: Callable[[], Any]) -> Any:
    """Run a deferred coroutine as the account that queued it (see `Store.defer`)."""
    with acting_for(account):
        return await make()


# The id counter is shared by every account: application ids are built from it, and two accounts
# drafting the same job must not get the same id. So it lives under the platform's own owner.
# `atsDiscoveredAt` (30 Nov) is the same kind of thing: the boards table is shared, so one
# discovery pass serves every account, and its clock must be shared too. Otherwise each account
# would search again on its own first run and overwrite the others' boards.
# 15 Dec (M44): `inboxRouteLastUid` too — the scheduled inbox check reads the shared alerts mailbox once for
# every account and routes each message by its plus-tag (`inbox_routing`), so its place in the mailbox is one.
# 15 Dec (M45): `killSwitches` (an admin's override of the kill switches) and `providerBalances` (the last
# balance check) are the platform's too: one for every account.
PLATFORM_KEYS = frozenset({"counter", "atsDiscoveredAt", "inboxRouteLastUid", "killSwitches", "providerBalances"})


def _kv_owner(session: Session, key: str) -> str:
    return PLATFORM if key in PLATFORM_KEYS else account_of(session)


def get_kv(session: Session, key: str, default: Any = None) -> Any:
    row = session.get(KvRow, (_kv_owner(session, key), key))
    return default if row is None else row.value


def fresh_channel_stats(session: Session) -> dict[str, Any]:
    """The channel strip's figures before any run: zero, with no timestamps ("not run yet")."""
    from . import companies as watchlist

    return {
        "board": {"queries": 0, "results": 0, "ranAt": None},
        "inbox": {"emails": 0, "jobs": 0, "checkedAt": None},
        "watchlist": {"companies": len(watchlist.watched(session)), "newSinceYesterday": 0, "checkedAt": None},
    }


def channel_stats(session: Session) -> dict[str, Any]:
    """The account's channel figures. 19 Dec: an account made at sign-up was never seeded with them,
    so one that has not searched yet reads the fresh figures rather than failing the Jobs screen."""
    return get_kv(session, "stats") or fresh_channel_stats(session)


def set_kv(session: Session, key: str, value: Any) -> None:
    owner = _kv_owner(session, key)
    row = session.get(KvRow, (owner, key))
    if row is None:
        session.add(KvRow(user_id=owner, key=key, value=value))
    else:
        row.value = value


def current_view(job: Job) -> Job:
    """The job as the screens read it (18 Nov): its description laid out by the current formatter,
    and its summary only while it still describes the post.

    The view is computed when a job is saved, and again when its description has changed since; this
    also covers jobs saved before it existed or under an older formatter (`description.VERSION`),
    so they read the same until `wera jobs reformat` stores theirs. A summary of a post that has since changed is hidden, not shown as
    if it were current: the person asks for a new one.
    """
    if not job.description_md:
        job.description_view = None
    else:
        view, key = job.description_view, description.source_key(job.description_md, title=job.title, company=job.company)
        if view is None or view.version != description.VERSION or view.of != key:
            job.description_view = description.describe(job.description_md, title=job.title, company=job.company)
    # 4 Dec (M13): the ad's language read again, so a job saved under the old marker-word check (or
    # whose ad was pasted in since) offers "Translate" as it should. Pure Python on the ad's first
    # few thousand characters, no query, so it is cheap on every read.
    job.language = normalise.detect_language(job.description_md)
    if job.summary is not None:
        from ..nodes import fit

        if job.summary.job_hash != fit.job_hash(job):
            job.summary = None
    return job


def save_job(
    session: Session,
    job: Job,
    evidence: FitEvidence | None = None,
    questions: list[str] | None = None,
    *,
    created_at: str | None = None,
    cv_version: int | None = None,
    cv_hash: str | None = None,
) -> None:
    """One job, and optionally the fit evidence that goes with it.

    Pass `cv_version` whenever `evidence` is given: it is part of the score's cache key, and a
    row without it is a score WERA can't tell is stale. `cv_hash` (`fit.scoring_fingerprint`) is
    the better key when the caller has the CV; without it the version is the key.
    """
    _fill_row(session, owned(session, JobRow, job.id), job, questions)
    if evidence is not None:
        from ..nodes.fit import RUBRIC, job_hash

        # COST-04: the cache key is the CV version, the model and the job's content — all three,
        # or the row can never be recognised as still valid. This wrote only the model, so every
        # score that arrived through here (the demo seed, a manual import) missed the cache and
        # was paid for again on the next pass. It also made the row unreadable to the staleness
        # check, which compares the same three things.
        fit = owned(session, FitReportRow, job.id)
        data = evidence.model_dump(mode="json")
        # A seeded or imported score is taken as today's rubric, like the CV version it is given.
        data["rubric"] = data.get("rubric") or RUBRIC
        if fit is None:
            session.add(
                FitReportRow(
                    job_id=job.id,
                    evidence=data,
                    model=evidence.model,
                    cv_version=cv_version,
                    cv_hash=cv_hash,
                    job_hash=job_hash(job),
                    created_at=created_at or iso(now_ms()),
                )
            )
        else:
            fit.evidence, fit.model = data, evidence.model
            fit.cv_version, fit.cv_hash, fit.job_hash = cv_version, cv_hash, job_hash(job)


def _fill_row(
    session: Session, row: JobRow | None, job: Job, questions: list[str] | None, data: dict[str, Any] | None = None
) -> JobRow:
    """Write `job` into `row`, or into a new row when there is none: `save_job`'s write, for a
    caller that already holds the row (3 Dec: `upsert_jobs` loads a batch's rows in one query, and
    a `session.get` per job here was a round trip per job). `data` is the job's dump when the
    caller has made it already."""
    if row is None:
        row = JobRow(id=job.id, questions=questions or [])
        session.add(row)
    row.dedupe_key = job.dedupe_key
    row.status = job.status
    row.title = job.title
    row.company = job.company
    row.posted_at = job.posted_at
    row.first_seen = job.first_seen
    row.snoozed_until = job.snoozed_until
    row.data = data if data is not None else current_view(job).model_dump(mode="json")
    if questions is not None:
        row.questions = questions
    return row


# 3 Dec: the fields a re-sighting moves on a job nothing else changed about (`upsert_jobs`). Those
# are written in place in the database (`Store._touch_jobs`), not by sending the whole job back.
BOOKKEEPING = ("lastSeen", "lastConfirmedAt")
# Ids per `IN (...)` when loading or touching a batch's rows: a feed run saves thousands.
ID_CHUNK = 500


def _chunks(ids: list[str]) -> Iterable[list[str]]:
    for at in range(0, len(ids), ID_CHUNK):
        yield ids[at : at + ID_CHUNK]


def _local(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000).astimezone()


def _hhmm(at: str) -> str:
    return _local(parse_ms(at)).strftime("%H:%M")


def _day_month(at: str) -> str:
    d = _local(parse_ms(at))
    return f"{d.day} {MONTHS[d.month - 1]}"


def _human(status: str) -> str:
    return status.replace("_", " ")


def _normal_iso(value: str | None) -> str | None:
    """A tracker date as the column keeps every timestamp: UTC, milliseconds and a Z."""
    return iso(parse_ms(value)) if value else None


def _applied_ms(value: str, now: int) -> int:
    """The applied date the person gave (TRK-02): a day in the future is a typo, not a plan. A day's
    slack, since the web sends 09:00 local on the day picked, which can be "tomorrow" in UTC."""
    at = parse_ms(value)
    if at > now + DAY:
        raise ApiError(422, "VALIDATION", "The applied date can't be in the future.")
    return at


def _run_name(channel: str) -> str:
    """What to call a run in a refusal. Three kinds of run share `intake_runs` now, and "a search
    is already running" is the wrong sentence for two of them — the Cancel button it points at is
    on a panel the person has to recognise before they can use it."""
    return {
        "rescore": "Re-scoring your shortlist is",
        "score_more": "Scoring more jobs is",
        "read_previews": "Reading previews is",
    }.get(channel, "A search is")


def _google_left(demo: bool) -> dict[str, int]:
    """H4 (21 Nov): the Serper day's share still unused, for Settings — every run and person counts
    against it (`Guard.left_today`) — and the lookups' reserve past it (23 Nov). Nothing in demo mode, without Redis, or with no daily limit:
    Settings then just doesn't say, rather than say something it can't know."""
    if demo:
        return {}
    from ..sources import targets
    from ..sources.provider_guard import Guard

    try:
        client = targets.connect()
    except ApiError:
        return {}
    guard = Guard(client, "serper")
    left_of = guard.left_today()
    if not left_of:
        return {}
    got = {"googleSearchesLeftToday": left_of[0], "googleSearchesPerDay": left_of[1]}
    # 23 Nov: the lookups' reserve, the part of the Serper day the searches leave for them.
    if (reserve := guard.lookups_left_today()) is not None:
        got |= {"lookupsLeftToday": reserve[0], "lookupsPerDay": reserve[1]}
    return got


def _required(app_id: str | None) -> str:
    """A graph node always has an application by the time it drafts; this says so out loud."""
    if not app_id:
        raise ApiError(409, "INVALID_STATE", "This thread has no application to draft into.")
    return app_id


# 21 Dec (page speed): how much of a post a list's brief copy keeps (`brief_job`): the Jobs screen shows a
# post only when a card is opened, and fetches the whole job then.
BRIEF_CHARS = 280


def brief_job(job: Job) -> Job:
    """A list's copy of a job without its whole post: the first `BRIEF_CHARS` characters, cut at a word,
    and no laid-out view. A job with no post at all stays as it is, so "no description" still reads so."""
    md = job.description_md
    if not md:
        return job.model_copy(update={"description_view": None})
    if len(md) > BRIEF_CHARS:
        cut = md[:BRIEF_CHARS]
        md = (cut.rsplit(" ", 1)[0] if " " in cut else cut).rstrip() + "…"
    return job.model_copy(update={"description_md": md, "description_view": None, "description_clipped": True})


# 21 Dec (page speed): `settle` at most once a minute per account and process. It ran on every read of the
# Jobs screen and the nav (three round trips each), for changes that move by the day: a snooze ending, a
# closing date passing. Cleared with the engine (`db.session.reset_caches`).
SETTLE_EVERY_MS = 60_000
_settled: dict[str, int] = {}


def forget_settled() -> None:
    _settled.clear()


@dataclass(frozen=True)
class JobCounts:
    """21 Dec (page speed): the Jobs screen's counts, read in one statement (`Store._job_counts`)."""

    hidden: int
    snoozed: int
    rejected: int
    near_misses: int
    awaiting_score: int
    fit_reports: int


class Store:
    """One unit of work on the database. Methods mirror the web app's API routes."""

    def __init__(self, session: Session, now: int | None = None):
        self.s = session
        self.now = now if now is not None else now_ms()
        self._cv_cache: MasterCV | None = None
        # Set by `decide` when an approval creates an application, so the route can hand it to
        # the graph thread it resumes.
        self.started_application_id: str | None = None
        # How many jobs `reset_job_world` removed, so `PUT /cv` can say so. Clearing someone's
        # list is not something to do silently, even when they asked for it.
        self.cleared_jobs = 0
        # What the last `put_profile` did to the list when "where" changed, for `PUT /profile`.
        self.where_change: WhereChange | None = None
        # Work to start once this unit of work is committed; see wera_agent/tasks.py.
        self.deferred: list[tuple[Callable[[], Any], str]] = []
        # 3 Dec: the singleton rows, held. The session's identity map holds rows weakly, so a row
        # nobody kept was read again on every lookup: `GET /jobs` read the settings 120 times.
        self._held: dict[type, Any] = {}

    @property
    def account(self) -> str:
        """The account this store works for (its session's)."""
        return account_of(self.s)

    def defer(self, make: Callable[[], Any], *, name: str) -> None:
        """Run this after the transaction closes, not inside it.

        Takes a function that *makes* the coroutine rather than a coroutine, so nothing exists
        until something is going to run it. Handed a live coroutine, any caller that didn't reach
        the route dependency's drain — the eval harness, a test calling a store method directly —
        left one un-awaited, which Python reports as a warning and which is a dropped task
        wearing a warning's clothes.
        """
        # The work runs later, on the event loop, where the request's account is no longer set. So the
        # account is captured here and restored around the work.
        self.deferred.append((partial(_as_account, self.account, make), name))

    # ---- loading ----

    def cv(self) -> MasterCV:
        if self._cv_cache is None:
            row = self.s.scalars(select(MasterCvRow).order_by(MasterCvRow.version.desc()).limit(1)).first()
            if row is None:
                raise ApiError(503, "NOT_SEEDED", "WERA has no CV yet. Run `wera reset` to set up the database.")
            self._cv_cache = MasterCV.model_validate(row.data)
        return self._cv_cache

    def _settings(self) -> dict[str, Any]:
        self._held[SettingsRow] = owned(self.s, SettingsRow)  # held, so the next lookup is the map's (3 Dec)
        return state.settings_data(self.s)

    def _save_settings(self, data: dict[str, Any]) -> None:
        state.save_settings_data(self.s, data)

    def _weights(self) -> FitWeights:
        return FitWeights.model_validate(self._settings()["weights"])

    def _cv_version_or_zero(self) -> int:
        """The newest CV's version, or 0 for an account that has not imported one yet (onboarding, 30 Nov)."""
        try:
            return self.cv().version
        except ApiError as exc:
            if exc.code == "NOT_SEEDED":
                return 0
            raise

    def _profile_or_none(self) -> SearchProfile | None:
        """The saved profile, or None for an account that hasn't built one yet (onboarding, 30 Nov)."""
        row = self._held[ProfileRow] = owned(self.s, ProfileRow)
        return None if row is None else SearchProfile.model_validate(row.data)

    def _profile_row(self) -> ProfileRow:
        """The one profile row. `seed()` creates it for real and demo databases alike, so its
        absence means an un-seeded or hand-edited database — which is worth saying out loud
        rather than raising `AttributeError` from somewhere three screens away."""
        row = self._held[ProfileRow] = owned(self.s, ProfileRow)
        if row is None:
            raise ApiError(500, "NOT_SEEDED", "This database has no search profile. Run `wera reset` to rebuild it.")
        return row

    def _profile(self) -> SearchProfile:
        return SearchProfile.model_validate(self._profile_row().data)

    def _job(self, row: JobRow) -> Job:
        return current_view(Job.model_validate(row.data))

    def _job_row(self, job_id: str) -> JobRow:
        row = owned(self.s, JobRow, job_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND", "That job doesn't exist.")
        return row

    def _evidence(self, job_id: str) -> FitEvidence:
        found = self._evidence_or_none(job_id)
        if found is None:
            raise ApiError(409, "NOT_SCORED", "That job hasn't been scored yet.")
        return found

    def _evidence_or_none(self, job_id: str) -> FitEvidence | None:
        """A job's fit evidence, or None when it has none.

        Not every stored job has one, and two of the reasons are by design rather than failure:
        a job hidden by the profile filters (MATCH-01) was filtered *before* any model call and
        will never have one, and a job past the day's scoring cap (MATCH-05) does not have one
        yet. A third is ordinary failure — the run stopped on budget, or one job's scoring call
        failed. Treating any of these as a missing attribute is what made the Jobs screen 500
        on a real database while demo mode, whose hidden jobs all carry fit reports, stayed green.

        Keywords come back filtered to the ones the post contains (`fit.with_posted_keywords`),
        so every reader — the ATS report, the skills line, the guard — measures the same list.
        """
        from ..nodes.fit import with_posted_keywords

        row = owned(self.s, FitReportRow, job_id)
        if row is None:
            return None
        evidence = FitEvidence.model_validate(row.evidence)
        job = owned(self.s, JobRow, job_id)
        return with_posted_keywords(evidence, self._job(job)) if job is not None else evidence

    def scoring_model(self) -> str:
        return self._settings()["models"]["scoring"]

    def _stale_score(self, job: Job) -> bool:
        """Whether this job's stored score was judged against something that has since changed.

        The same three-part key `fit.cached_evidence` uses — CV version, model, job content —
        read on the *path that shows a score to someone*, which is the half that was missing.

        **Only an actual mismatch counts.** A row with no `cv_version` or no `job_hash` predates
        them being written (see `save_job`), and "WERA can't tell" is not the same claim as "this
        is out of date". The same restraint `liveness` shows in only reporting `gone` on positive
        evidence: a badge nobody can act on teaches people to ignore badges.
        """
        from ..nodes.fit import current_model, current_rubric, job_hash

        row = owned(self.s, FitReportRow, job.id)
        if row is None:
            return False
        # The scoring fingerprint when the score has one (18 Nov): a save that changed nothing the
        # scorer reads is not a reason to call a score out of date. The version otherwise.
        if row.cv_hash is not None:
            if row.cv_hash != self.cv_fingerprint():
                return True
        elif row.cv_version is not None and row.cv_version != self.cv().version:
            return True
        if row.model and not current_model(self.s, job, row.model, self.scoring_model()):
            return True
        # A score from an older rubric is out of date in the same way (MATCH-04): the 16 Nov
        # rubric stopped charging a job for being somewhere other than the CV's home city.
        if not current_rubric(row.evidence):
            return True
        return bool(row.job_hash) and row.job_hash != job_hash(job)

    def _next_id(self) -> int:
        n = int(get_kv(self.s, "counter", 0)) + 1
        set_kv(self.s, "counter", n)
        return n

    # ---- time-based progress: drafts and demo runs advance on read ----

    def settle(self) -> None:
        now = self.now
        last = _settled.get(self.account)
        if last is None or not 0 <= now - last < SETTLE_EVERY_MS:
            _settled[self.account] = now
            self._wake_and_close()
        # Intake runs are only simulated in demo mode, and animate on every read. A real run is finished by
        # the intake graph when its channels have actually answered, so advancing it on a timer here would
        # overwrite real results with demo seeds.
        if not get_settings().wera_demo_mode:
            return
        for run in self.s.scalars(select(IntakeRunRow).where(IntakeRunRow.status == "running")).all():
            if run.channel == "read_previews":
                continue  # 23 Nov: really run in the demo too (fixtures, no request), and finished by its own work
            elapsed = now - parse_ms(run.started_at)
            run.progress = min(1, elapsed / run.duration_ms)
            self._animate_demo_phase(run)
            if elapsed >= run.duration_ms:
                self._finish_run(run)
        self.s.flush()

    def _wake_and_close(self) -> None:
        """Snoozes that have ended, and jobs past their closing date (`settle`, once a minute)."""
        now = self.now
        for row in self.s.scalars(select(JobRow).where(JobRow.status == "snoozed")).all():
            if row.snoozed_until and parse_ms(row.snoozed_until) <= now:
                job = self._job(row)
                # A snoozed preview (21 Nov) wakes as a preview: it was never read, and on the
                # shortlist with no fit it would only be waiting for a score on its summary.
                woke = "preview" if self._unread_preview(job) else "new"
                job.status, job.snoozed_until = woke, None
                save_job(self.s, job)
        # Drafting is no longer time-based: the application graph moves an application to
        # ready_for_review when its nodes have actually finished (see graphs/application.py).
        self._close_past_deadline()
        self.s.flush()

    def _close_past_deadline(self) -> int:
        """LIFE-02: a job whose closing date has passed is closed, with no check needed — the
        employer said when, in advance. A day of slack for time zones and "closes today"."""
        closed = 0
        # 3 Dec: the ids and dates only; a job is read whole when it is to be closed. This runs on
        # every read of the Jobs screen and the nav.
        closes_at = JobRow.data["closesAt"].as_string()
        dated = self.s.execute(
            select(JobRow.id, closes_at).where(JobRow.status.in_(("new", "shortlisted", "snoozed")), closes_at.is_not(None))
        ).all()
        for job_id, closes in dated:
            if not closes:
                continue
            try:
                past = parse_ms(closes) + DAY < self.now
            except (ValueError, TypeError):
                continue
            if past:
                job = self._job(self._job_row(job_id))
                job.status, job.closed_at = "closed", iso(self.now)
                save_job(self.s, job)
                closed += 1
        if closed:
            logfire.info("Closed {count} job(s) past their closing date", count=closed)
        return closed

    # Where fetching ends and scoring begins on the demo's bar, mirroring `intake.SEARCH_SHARE`.
    # Duplicated rather than imported: `graphs.intake` imports this module, and the demo's
    # fractions below are hand-tuned for watchability anyway, so they are not the same number
    # wearing two hats.
    DEMO_SEARCH_SHARE = 0.25

    # DEMO-01: the stages a demo run walks through, as (fraction reached, phase, detail). The demo
    # has to exercise the real stage vocabulary — it is where anyone sees this screen first, and a
    # demo that sat on one phase would make the checklist look broken rather than the run look
    # fast.
    DEMO_STAGES: dict[str, tuple[tuple[float, str, str], ...]] = {
        "board_search": (
            (0.0, "searching", "gradcracker.com"),
            (0.12, "searching", "brightnetwork.co.uk"),
            (0.2, "scraping", "boards.greenhouse.io"),
            (0.25, "collapsing", "118 sightings"),
            (0.3, "filtering", "118 found"),
            (0.35, "scoring", ""),
            (0.99, "closing", "checking which jobs are still open"),
        ),
        "email_alert": (
            (0.0, "reading", "Job alerts"),
            (0.25, "collapsing", "9 sightings"),
            (0.3, "filtering", "9 found"),
            (0.35, "scoring", ""),
            (0.99, "closing", "checking which jobs are still open"),
        ),
        "watchlist": (
            (0.0, "feeds", "32 employers"),
            (0.25, "collapsing", "41 sightings"),
            (0.3, "filtering", "41 found"),
            (0.35, "scoring", ""),
            (0.99, "closing", "checking which jobs are still open"),
        ),
        "rescore": ((0.0, "scoring", ""),),
        "score_more": ((0.0, "scoring", ""),),
    }

    # An empty `detail` in `DEMO_STAGES` means "name the job being scored", rotated by `done`.
    # A fixed string here would have left the demo's longest phase showing one unchanging line
    # for its whole duration — a faithful reproduction of the bug this stage vocabulary exists
    # to fix, in the one place anyone looks at it first.
    DEMO_SCORING: tuple[str, ...] = (
        "Machine Learning Engineer · Fernhill AI",
        "Software Engineer, AI Platform · Northwind Labs",
        "Graduate Data Engineer · Harbour Analytics",
        "Junior ML Platform Engineer · Marlow Bio",
        "Platform Engineer · Saltmarsh",
        "Graduate Software Engineer · Brightwater Energy",
    )

    def _animate_demo_phase(self, run: IntakeRunRow) -> None:
        """Walk a demo run through the stage list, so the checklist has something to show."""
        stages = self.DEMO_STAGES.get(run.channel)
        if not stages:
            return
        reached = [s for s in stages if run.progress >= s[0]] or [stages[0]]
        _, run.phase, detail = reached[-1]
        if run.channel == "board_search":
            run.queries = js_round(20 * min(run.progress / self.DEMO_SEARCH_SHARE, 1))
        # `done`/`total` are what the screen reads under the bar, so the demo animates them too —
        # otherwise the demo's bar has no label beneath it.
        if run.phase == "scoring":
            run.done, run.total = js_round(12 * (run.progress - 0.35) / 0.64), 12
        elif run.channel == "board_search":
            run.done, run.total = run.queries, 20
        run.detail = detail or self.DEMO_SCORING[run.done % len(self.DEMO_SCORING)]

    def _finish_run(self, run: IntakeRunRow) -> None:
        now = self.now
        run.status, run.progress = "succeeded", 1
        run.finish(now)
        if run.settled:
            return
        run.settled = True
        stats = channel_stats(self.s)

        if run.channel == "board_search":
            run.queries = 20
            if not get_kv(self.s, "firstRunDelivered", False):
                set_kv(self.s, "firstRunDelivered", True)
                added = []
                for seed in first_run_seeds():
                    job, evidence, questions = seed_to_job(seed, now)
                    job.first_seen = iso(now)
                    job.found_by = FoundBy(run_id=run.id, channel="board_search", at=iso(now))
                    save_job(
                        self.s,
                        job,
                        evidence,
                        questions,
                        created_at=iso(now),
                        cv_version=self.cv().version,
                        cv_hash=self.cv_fingerprint(),
                    )
                    added.append(job.id)
                run.results, run.new_jobs, run.credits_used = 118, len(added), 40 + len(added) * 5
            else:
                # SRCH-05: URLs already known are skipped, so a repeat run scrapes nothing — and
                # SRCH-10: the searches themselves come from the crawl cache, which is the 40
                # credits this used to spend anyway. A repeat run inside the window is free.
                run.results, run.new_jobs = 112, 0
                run.credits_used, run.credits_saved = 0, 40
            stats = {**stats, "board": {"queries": 20, "results": run.results, "ranAt": iso(now)}}
        elif run.channel == "email_alert":
            run.results = run.new_jobs = 0
            stats = {**stats, "inbox": {**stats["inbox"], "checkedAt": iso(now)}}
            data = self._settings()
            self._save_settings({**data, "inbox": {**data["inbox"], "lastCheckedAt": iso(now)}})
        else:
            run.queries = stats["watchlist"]["companies"]
            run.results = run.new_jobs = 0
            stats = {**stats, "watchlist": {**stats["watchlist"], "checkedAt": iso(now)}}
        set_kv(self.s, "stats", stats)

    def record_channel_stats(self, channel: str, *, queries: int, results: int, new_jobs: int, emails: int = 0) -> None:
        """The channel strip's figures after a real run.

        Demo mode has `_finish_run` for this; a real run has to write them itself, or the
        shortlist would keep showing the state of a run that happened days ago.
        """
        stats = channel_stats(self.s)
        at = iso(self.now)
        if channel == "board_search":
            stats = {**stats, "board": {"queries": queries, "results": results, "ranAt": at}}
        elif channel == "email_alert":
            stats = {**stats, "inbox": {**stats["inbox"], "emails": emails, "jobs": results, "checkedAt": at}}
            data = self._settings()
            self._save_settings({**data, "inbox": {**data["inbox"], "lastCheckedAt": at}})
        else:
            stats = {**stats, "watchlist": {**stats["watchlist"], "newSinceYesterday": new_jobs, "checkedAt": at}}
        set_kv(self.s, "stats", stats)

    # ---- reads ----

    def scored_or_none(self, job: Job, weights: FitWeights | None = None) -> ScoredJob | None:
        """The job with its fit report, or None when it hasn't been scored.

        There is deliberately no placeholder score here. A zero would sort it to the bottom of
        a ranked list as though a model had judged it and found nothing, which is a claim about
        the job rather than about WERA's progress through the queue.
        """
        return self.scored(job, weights) if self._evidence_or_none(job.id) else None

    def learned_ranking(self) -> bool:
        """MATCH-12's switch: on unless the person turned it off in Settings."""
        return self._settings().get("learnedRanking") is not False

    def daily_score_limit(self) -> bool:
        """MATCH-05's switch: the 24-hour scoring ceiling, on unless turned off in Settings."""
        return self._settings().get("dailyScoreLimit") is not False

    def previews_outside_places(self) -> bool:
        """SRCH-32's switch (23 Nov): list previews outside the person's places, on unless turned off."""
        return self._settings().get("showPreviewsOutsidePlaces") is not False

    def score_allowance(self) -> int | None:
        """How many more jobs may be scored now, or None when the daily limit is switched off.
        15 Dec (M45): 0 while an admin has scoring killed (`services.kill`), limit or no limit."""
        if kill.killed("scoring"):
            return 0
        if not self.daily_score_limit():
            return None
        # 15 Dec (M47): the plan's day (`services.plans`); self-hosted, `max_scored_per_day` as before.
        return max(self.plan_limits().scores_per_day - self.scored_today(), 0)

    def plan_limits(self) -> Limits:
        """15 Dec (M47): this account's effective limits: its plan's, an admin's override, or self-hosted the
        platform's (`services.plans.plan_limits`)."""
        from .plans import plan_limits

        return plan_limits(self.s, saved=self._settings())

    def firecrawl_week_cap(self) -> int:
        """15 Dec (M47): the Firecrawl credits this account may spend over any seven days: its plan's, or
        self-hosted `max_credits_per_week`."""
        return self.plan_limits().firecrawl_per_week

    def _assert_score_room(self) -> None:
        """A 429 `DAILY_CAP` when the day's scoring is used; 15 Dec (M45): a 503 `SCORING_PAUSED` while an admin
        has scoring killed."""
        if kill.killed("scoring"):
            raise ApiError(503, "SCORING_PAUSED", kill.words("scoring"))
        if self.score_allowance() == 0:
            raise ApiError(429, "DAILY_CAP", self.score_cap_message())

    def score_cap_message(self) -> str:
        """Why scoring stopped, and when it can start again: the oldest score in the window ages
        out 24 hours after it was made, so that is when the next one is allowed. 15 Dec (M45): or that an
        admin paused it."""
        if kill.killed("scoring"):
            return kill.words("scoring")
        limit = self.plan_limits().scores_per_day
        oldest = self.s.scalar(
            select(func.min(LlmCallRow.called_at)).where(
                LlmCallRow.task.in_(SCORE_TASKS),
                LlmCallRow.attempt == 1,
                LlmCallRow.called_at >= max(iso(self.now - DAY), str(get_kv(self.s, SCORE_WINDOW_KEY) or "")),
            )
        )
        when = f"; the next frees at {_hhmm(iso(parse_ms(oldest) + DAY))}" if oldest else ""
        return (
            f"The scoring limit of {limit} jobs in 24 hours is used up{when}. The rest are waiting. "
            "Turn the daily limit off in Settings to keep going; the weekly budget still applies."
        )

    # ---- MATCH-13: what the decisions suggest changing ----

    def learning_suggestions(self) -> SuggestionList:
        profile = self._profile()
        learned = learning.learn(self.s, self.cv().version, profile)
        dismissed = set(get_kv(self.s, learning.DISMISSED_KEY) or [])
        items = learning.suggestions(learned, profile, dismissed)
        # 20 Nov: and the titles WERA keeps nearly matching, after what the decisions say.
        have = {s.id for s in items}
        items += [s for s in learning.near_miss_titles(self.s, profile, dismissed) if s.id not in have]
        return SuggestionList(items=items, decisions=learned.decisions)

    def _suggestion(self, suggestion_id: str) -> Suggestion:
        found = next((s for s in self.learning_suggestions().items if s.id == suggestion_id), None)
        if found is None:
            raise ApiError(404, "NOT_FOUND", "That suggestion no longer applies.")
        return found

    def accept_suggestion(self, suggestion_id: str) -> SearchProfile:
        """The person said yes (PRF-04): the change goes into their profile, through the same save
        an edit does. An accepted exclusion also narrows the searches (PRF-06)."""
        suggestion = self._suggestion(suggestion_id)
        profile = self.put_profile(learning.apply_suggestion(self._profile(), suggestion))
        if suggestion.kind == "exclude_term":
            terms = [t for t in get_kv(self.s, learning.LEARNED_EXCLUDES_KEY) or [] if t.lower() != suggestion.value.lower()]
            set_kv(self.s, learning.LEARNED_EXCLUDES_KEY, [*terms, suggestion.value])
        logfire.info("Accepted a learned suggestion: {kind}", kind=suggestion.kind, value=suggestion.value)
        return profile

    def dismiss_suggestion(self, suggestion_id: str) -> SuggestionList:
        """Not offered again, whatever later decisions say."""
        dismissed = list(get_kv(self.s, learning.DISMISSED_KEY) or [])
        if suggestion_id not in dismissed:
            set_kv(self.s, learning.DISMISSED_KEY, [*dismissed, suggestion_id])
        self.s.flush()
        return self.learning_suggestions()

    def count_jobs(self, status: str) -> int:
        """How many jobs hold a status, counted in the database rather than by building them."""
        return self.s.scalar(select(func.count()).select_from(JobRow).where(JobRow.status == status)) or 0

    def awaiting_score(self) -> int:
        """New jobs with no fit report: past the day's cap (MATCH-05), or left by a failed run."""
        stmt = (
            select(func.count())
            .select_from(JobRow)
            .outerjoin(FitReportRow, FitReportRow.job_id == JobRow.id)
            .where(JobRow.status == "new", FitReportRow.job_id.is_(None))
        )
        return self.s.scalar(stmt) or 0

    def stale_on_board(self) -> int:
        """Jobs on the board with a score from before the CV changed (18 Nov): what the Jobs screen
        offers to re-score once the review list is done. Unscored jobs are `awaiting_score`."""
        if not self.awaiting_score() and not self.s.scalar(select(func.count()).select_from(FitReportRow)):
            return 0
        waiting = self.jobs_needing_score(cv_version=self.cv().version, model=self.scoring_model())
        fits = self._fit_rows([j.id for j in waiting])  # one query, not one per job (3 Dec)
        return sum(1 for j in waiting if j.id in fits)

    def scored_today(self) -> int:
        """How many jobs reached the scoring tier in the last 24 hours (MATCH-05).

        Counted from `llm_calls`, not from a tally WERA keeps: the gateway writes a row per call
        whether or not the work it paid for succeeded, so this cannot drift from what was spent.
        One `fit.score` call is one job.

        It only became load-bearing with batching. The cap used to be enforced by handing the
        whole day's allowance to a single run's pre-filter, so nothing had to remember anything;
        now the allowance goes out in batches of eight and three "score more" clicks have to add
        up to no more than one old run was permitted.

        First attempts only (17 Nov): a retry is the same job asked again, and counting it — with a
        failure the gateway had recorded twice — put 40 rows against 38 jobs on 16 Nov.
        """
        # From the later of a day ago and the last reset (18 Nov): a reset deletes the scores those
        # calls bought, and counting them left a cleared list that couldn't be scored until the
        # next day. The weekly budget still counts every call (COST-01).
        since = max(iso(self.now - DAY), str(get_kv(self.s, SCORE_WINDOW_KEY) or ""))
        written = self.s.scalar(
            select(func.count())
            .select_from(LlmCallRow)
            .where(LlmCallRow.task.in_(SCORE_TASKS), LlmCallRow.attempt == 1, LlmCallRow.called_at >= since)
        )
        # Plus this unit of work's own calls, which are written only when it commits (`gateway._record`).
        pending = sum(
            1 for r in pending_calls(self.s) if r["task"] in SCORE_TASKS and r["attempt"] == 1 and r["called_at"] >= since
        )
        return int(written or 0) + pending

    def jobs_needing_score(self, *, cv_version: int, model: str, scope: str = "board") -> list[Job]:
        return self._needing_score(cv_version=cv_version, model=model, scope=scope)[0]

    def _needing_score(self, *, cv_version: int, model: str, scope: str = "board") -> tuple[list[Job], dict[str, FitReportRow]]:
        """Every new job whose score is missing or no longer valid (SCH-02, COST-04).

        The gap this closes: `judge` scored only the jobs the *current run* had just found. Two
        consequences, and the person reported both. A job past the day's cap (MATCH-05) was never
        revisited, because a board search skips URLs it already knows (SRCH-05) so the job was
        never found again — it sat on the list unscored for good. And after a CV change every
        stored score was invalid at once, with nothing to recompute any of them.

        Asked with the predicate that decides whether to pay — `fit.score_is_current`, which `cached_evidence` asks — so
        this can never disagree with it and re-score something that was fine. `status == "new"`
        keeps it off the thousands of hidden jobs, which are filtered before any model call and
        are not waiting for anything.
        """
        from ..nodes import fit

        # Newest first, so the order is deterministic and the day's cap favours recent postings
        # when the embedding pre-filter has nothing to choose between.
        if scope == "cv":
            # 6 Dec (M22): what a CV save re-scores — the review list, then the board, then the jobs
            # the fit bar hid. Saving with nothing shortlisted used to re-score nothing at all (the
            # review list alone), so an added skill reached no score until the next search, and a
            # job hidden under the bar never had the chance to come back.
            jobs, fits = self._cv_scope()
        else:
            if scope == "review":
                rows = self._review_rows()
            else:
                rows = self.s.scalars(select(JobRow).where(JobRow.status == "new").order_by(JobRow.first_seen.desc())).all()
            jobs = [self._job(r) for r in rows]
            # 3 Dec: the fit reports in one query, held while `cached_evidence` looks each one up,
            # which is then the session's map and not a round trip. A job with none needs a score.
            fits = self._fit_rows([j.id for j in jobs])
        fingerprint = self.cv_fingerprint()
        waiting = [
            j
            for j in jobs
            if j.id not in fits or not fit.score_is_current(self.s, j, cv_version=cv_version, model=model, cv_hash=fingerprint)
        ]
        return waiting, fits

    def _review_rows(self) -> list[JobRow]:
        """The review list (18 Nov): what the person is acting on — shortlisted, in an application,
        or with a pack in Review or the tracker — newest first. Re-scored before the board."""
        applied = select(ApplicationRow.job_id).where(ApplicationRow.status != "discarded")
        return list(
            self.s.scalars(
                select(JobRow)
                .where(JobRow.status.in_(("shortlisted", "in_application")) | JobRow.id.in_(applied))
                .order_by(JobRow.first_seen.desc())
            ).all()
        )

    def _fit_hidden_rows(self) -> list[JobRow]:
        """Jobs the fit bar hid (`fit_bar`, "Fit 3.2, below your bar of 4"), first seen in the
        Upskills window, newest first (6 Dec, M22). Only those: a job hidden by the filters, as a
        duplicate or by the person has no score a new CV could lift, and an older one isn't
        counted anywhere a new score would show."""
        from .upskills import WINDOW_DAYS

        since = iso(self.now - WINDOW_DAYS * DAY)
        return list(
            self.s.scalars(
                select(JobRow)
                .join(FitReportRow, FitReportRow.job_id == JobRow.id)
                .where(
                    JobRow.status == "hidden",
                    JobRow.first_seen >= since,
                    light_field(self.s, "hiddenReason").like(f"{filters.FIT_BELOW}%"),
                )
                .order_by(JobRow.first_seen.desc())
            ).all()
        )

    def _cv_scope(self) -> tuple[list[Job], dict[str, FitReportRow]]:
        """Scope `"cv"`'s jobs in the order the day's cap should spend on them (6 Dec, M22): the
        review list newest first, then the board, then the fit-hidden jobs, each of those two by
        its previous total, best first — the likeliest to matter are re-scored before the cap is
        reached. A board job with no score yet comes after the scored ones (a job its first search
        left unscored waits as it did). With their fit reports, read once."""
        review = self._review_rows()
        mine = {r.id for r in review}
        board = [
            r
            for r in self.s.scalars(select(JobRow).where(JobRow.status == "new").order_by(JobRow.first_seen.desc())).all()
            if r.id not in mine
        ]
        hidden = [r for r in self._fit_hidden_rows() if r.id not in mine]
        rows = [*review, *board, *hidden]
        jobs = {r.id: self._job(r) for r in rows}
        fits = self._fit_rows(list(jobs))
        weights = self._weights()

        def previous(row: JobRow) -> float:
            report = fits.get(row.id)
            if report is None:
                return -1.0
            try:
                evidence = FitEvidence.model_validate(report.evidence)
            except ValidationError:
                return -1.0
            job = jobs[row.id]
            return build_fit_report(job.id, evidence, job.posted_at, rough_only(job), weights, self.now).total

        # `sorted` is stable, so equal totals keep the newest first.
        ordered = [*review, *sorted(board, key=lambda r: -previous(r)), *sorted(hidden, key=lambda r: -previous(r))]
        return [jobs[r.id] for r in ordered], fits

    def _fit_rows(self, job_ids: list[str]) -> dict[str, FitReportRow]:
        """The account's fit reports for these jobs, by job id, loaded `ID_CHUNK` at a time (3 Dec).

        Held by the caller for as long as it reads them: `owned(FitReportRow)` lookups (in `scored`,
        `_stale_score`, `fit.cached_evidence`) are then answered by the session's identity map. A
        job with no report isn't in the dict, and needs no lookup to know it.
        """
        found: dict[str, FitReportRow] = {}
        for chunk in _chunks(list(dict.fromkeys(job_ids))):
            for row in self.s.scalars(select(FitReportRow).where(FitReportRow.job_id.in_(chunk))):
                found[row.job_id] = row
        return found

    def rescored_on_save(self) -> int:
        """The scored jobs a CV save that moves the scorer's fingerprint re-scores straight away
        (`put_cv`, CV-08), for Upskills' "Add to my skills" and the CV page to say (23 Nov). 6 Dec
        (M22): scope `"cv"`'s — the review list, the board and the fit-hidden jobs — not the review
        list alone; the day's allowance is said beside it (`score_allowance`)."""
        applied = select(ApplicationRow.job_id).where(ApplicationRow.status != "discarded")
        stmt = (
            select(func.count())
            .select_from(JobRow)
            .join(FitReportRow, FitReportRow.job_id == JobRow.id)
            .where(JobRow.status.in_(("shortlisted", "in_application", "new")) | JobRow.id.in_(applied))
        )
        return int(self.s.scalar(stmt) or 0) + len(self._fit_hidden_rows())

    def list_awaiting_score(self, *, limit: int) -> list[Job]:
        """New jobs with no fit report, newest first — the queue, not just its size.

        These are jobs WERA found, stored and filtered *in*: they passed the profile and are
        waiting on a model. The screen only ever had the count, so they were invisible, and
        before `jobs_needing_score` they could wait indefinitely — found, kept, and never shown.
        Capped like the hidden sample, with `awaiting_score()` as the true figure.
        """
        rows = self.s.scalars(
            select(JobRow)
            .outerjoin(FitReportRow, FitReportRow.job_id == JobRow.id)
            .where(JobRow.status == "new", FitReportRow.job_id.is_(None))
            .order_by(JobRow.first_seen.desc())
            .limit(limit)
        ).all()
        return [self._job(r) for r in rows]

    def list_unscored(self, status: str, *, limit: int) -> list[Job]:
        """Jobs as stored, with no fit report attached.

        For `hidden` this is the only correct shape: MATCH-01 filters before any model call, so
        a hidden job has a `hiddenReason` and never a score. The limit is because a profile that
        filters hard produces thousands of these, and the screen shows a count and a sample.
        """
        rows = self.s.scalars(select(JobRow).where(JobRow.status == status).limit(limit)).all()
        return [self._job(r) for r in rows]

    def _near_miss_clause(self):  # noqa: ANN202 — a SQLAlchemy expression
        """Hidden as a near miss (`filters.NEAR_MISS`). The reason lives in the job's JSON, so this
        matches its text.

        3 Dec: the `hiddenReason` field, not the whole job cast to text, which made Postgres write
        out every hidden job (2,874 of them, 28 MB) for each of the Jobs screen's three uses: 0.5 s
        each, 0.2 s now. Never null, so `not_` of it, beside `status == "hidden"`, is "every other
        hidden job", as it was.

        4 Dec: written out as `NEAR_MISS_SQL`, the predicate of the partial index `ix_jobs_hidden_near`
        (0025), so Postgres reads the near misses from it. Built from bound values, the planner can't
        prove a prepared query implies the index's predicate, and read every hidden job's JSON again
        (~3,400 rows, 3.4 s)."""
        # The whole predicate, status too: a bound `status` would leave the planner unable to prove it.
        return literal_column(f"(status = 'hidden' AND {NEAR_MISS_SQL})", Boolean)  # a boolean it can negate

    def hidden_sample(self, *, limit: int) -> list[Job]:
        """The hidden jobs the screen lists: near misses first, then the rest, newest first.

        An arbitrary 50 of 2,363 told the person nothing (14 Nov). The near misses are the ones
        worth a look, and where "Find more" points once every search has been sent.
        """
        # Two statements on purpose (21 Dec review): one sorted by a CASE over the near-miss JSON read every
        # hidden job, where these each stop at `limit` on their index (`ix_jobs_hidden_near`, the status one).
        base = select(JobRow).where(JobRow.status == "hidden")
        near = self.s.scalars(base.where(self._near_miss_clause()).order_by(JobRow.first_seen.desc()).limit(limit)).all()
        rest = self.s.scalars(
            base.where(not_(self._near_miss_clause())).order_by(JobRow.first_seen.desc()).limit(limit - len(near))
        ).all()
        return [self._job(r) for r in [*near, *rest]]

    def count_near_misses(self) -> int:
        return int(
            self.s.scalar(select(func.count()).select_from(JobRow).where(JobRow.status == "hidden", self._near_miss_clause()))
            or 0
        )

    def _job_counts(self) -> JobCounts:
        """21 Dec (page speed): `count_jobs` for three statuses, `count_near_misses`, `awaiting_score` and
        the fit reports' total, as one statement rather than six round trips. Each subquery names the
        account itself: a select of subqueries has no table of its own for the tenancy listener to scope."""
        mine = JobRow.user_id == self.account

        def jobs(*where) -> Any:
            return select(func.count()).select_from(JobRow).where(mine, *where).scalar_subquery()

        unscored = (
            select(func.count())
            .select_from(JobRow)
            .outerjoin(FitReportRow, (FitReportRow.job_id == JobRow.id) & (FitReportRow.user_id == JobRow.user_id))
            .where(mine, JobRow.status == "new", FitReportRow.job_id.is_(None))
            .scalar_subquery()
        )
        fits = select(func.count()).select_from(FitReportRow).where(FitReportRow.user_id == self.account).scalar_subquery()
        row = self.s.execute(
            select(
                jobs(JobRow.status == "hidden"),
                jobs(JobRow.status == "snoozed"),
                jobs(JobRow.status == "rejected"),
                jobs(JobRow.status == "hidden", self._near_miss_clause()),
                unscored,
                fits,
            )
        ).one()
        return JobCounts(*(int(n or 0) for n in row))

    # ---- previews (21 Nov, SRCH-26, SRCH-32) ----

    # How many previews the Jobs screen is sent, best match first; `previews_total` is the count.
    PREVIEWS_SHOWN = 100

    def _unread_preview(self, job: Job) -> bool:
        """A job that is a preview nobody has read: ranked as one and never scored. What a snoozed
        preview wakes as, and what a decision on one has to read first."""
        return job.preview_match is not None and owned(self.s, FitReportRow, job.id) is None

    def save_previews(self, jobs: list[Job], *, run_ids: dict[str, str] | None = None) -> int:
        """A search's previews (`normalise.from_lead`), after the hard filters. Returns how many
        are new to the database.

        **The filters first, and what they hide isn't kept** (MATCH-01): a preview is a lead a
        search *would* have read, so one with an excluded word, a level above the search or an
        advert for a paid scheme (`filters.SCHEME`) was never going to be — and hundreds of hidden
        previews a search would bury the hidden list's near misses. No model is asked anything. A
        lead WERA already has as a job (a copy found on a board, say) merges into it as a second
        source, as any re-sighting does, and keeps that job's status.

        **Except where it is** (SRCH-32, 23 Nov): a lead hidden by the location rule and nothing
        else (`filters.only_place`) is kept as a preview, tagged outside the person's places when
        listed (`list_previews`) — the person asked to choose, rather than have them hidden.
        """
        if not jobs:
            return 0
        profile = self._profile()
        kept, hidden = filters.apply(jobs, profile, self.now)
        elsewhere = [j for j in hidden if filters.only_place(j, j.hidden_reason, profile, self.now)]
        for job in [*kept, *elsewhere]:
            job.status, job.hidden_reason = "preview", None
        _stored, new_ids = self.upsert_jobs([*kept, *elsewhere], run_ids=run_ids)
        return len(new_ids)

    def list_previews(self, *, limit: int | None = None, outside: bool | None = None) -> list[Job]:
        """Previews, best match first (`preview_match`), then newest posted; unranked ones last.

        23 Nov (SRCH-32): each is tagged `outside_places` when the profile's location rule, as it is
        now, would hide it, and those come after every preview in the person's places. `outside`:
        None follows the person's switch (`previews_outside_places`), True lists them whatever it
        says, False never — so a search's own reads, which list with None, skip them when it is off.
        """
        include = self.previews_outside_places() if outside is None else outside
        profile = self._profile()
        rows = self.s.scalars(select(JobRow).where(JobRow.status == "preview")).all()
        jobs = [self._job(r) for r in rows]
        for job in jobs:
            job.outside_places = True if filters.wrong_location(job, profile) else None
        if not include:
            jobs = [j for j in jobs if not j.outside_places]
        jobs.sort(key=lambda j: j.posted_at or "", reverse=True)
        jobs.sort(key=lambda j: j.preview_match if j.preview_match is not None else -1.0, reverse=True)
        jobs.sort(key=lambda j: bool(j.outside_places))
        return jobs[:limit] if limit is not None else jobs

    def read_preview(self, job_id: str) -> PreviewRead:
        """`POST /jobs/{id}/read` (21 Nov): a preview read in full and scored, at the person's ask.

        One lookup for the employer's own posting, the normal read ladder on it, then a normal
        score (`fit.evidence_for`) — one `fit.score` call, which counts towards the day's scoring
        limit (MATCH-05) like any other, so a spent limit refuses before anything is fetched. With
        no original, the preview is scored on its summary, rough-only (MATCH-04). Read in full, the
        hard filters apply again — the posting may name a place or a level its summary didn't — and
        a job they hide is saved hidden, with no score, and said so.

        The fit bar (MATCH-01) is not applied: the person asked for this one by name, as with a
        pasted job (ATS-04), and a score they asked for is shown whatever it is.
        """
        from ..llm.gateway import MESSAGES
        from ..nodes import fit

        row = self._job_row(job_id)
        preview = self._job(row)
        if preview.status != "preview":
            if preview.status == "new" and self.scored_or_none(preview) is not None:
                return PreviewRead(job=self.scored(preview), original=False)  # read already
            raise ApiError(409, "NOT_A_PREVIEW", f"{preview.title} at {preview.company} has already been read.")
        self._assert_score_room()
        self._assert_budget()  # COST-01

        job, original = self._read_in_full(preview)
        # 23 Nov (MATCH-01): never hidden for where it is — the person asked for this one by name.
        reason = filters.hidden_reason(job, self._profile(), self.now, places=False)
        if reason is not None:
            job.status, job.hidden_reason = "hidden", reason
        stored, _new = self.upsert_jobs([job])
        job = stored[0]
        if reason is not None:
            self.s.flush()
            logfire.info("Preview {job_id} read and hidden: {reason}", job_id=job.id, reason=reason, original=original)
            return PreviewRead(job=None, hidden_reason=reason, original=original)
        evidence, _, code = fit.evidence_for(self.s, job, self.cv(), model=self.scoring_model(), now=self.now)
        if evidence is None:
            raise ApiError(
                424,
                code or "SCORE_FAILED",
                f"WERA read the job but couldn't score it, so it stays a preview. {MESSAGES.get(code or '', 'Try again in a moment.')}",
            )
        self.s.flush()
        logfire.info("Preview {job_id} read in full", job_id=job.id, original=original, via=job.via)
        return PreviewRead(job=self.scored(job), original=original)

    def _read_in_full(self, preview: Job) -> tuple[Job, bool]:
        """The preview read (`previews.read_many`), or in the demo its fixture's full ad (DEMO-02:
        no outbound request). Returns the job as read and whether its original was found."""
        from ..sources import previews

        if get_settings().wera_demo_mode:
            seed = next((p for p in fixture("jobs.json").get("previews", []) if p["id"] == preview.id), None)
            if seed is None or not seed.get("fullDescription"):
                return previews.unread(preview), False
            page = preview.model_copy(update={"description_md": seed["fullDescription"], "description_status": "full"})
            return previews.absorb(preview, page.model_copy(update={"status": "new"})), True

        from .plans import provider_caps

        week_left = max(0, self.firecrawl_week_cap() - self.credits_this_week())
        # No crawl cache on a click: it commits on its own connection, and the request's
        # transaction is open around this — on SQLite, a second writer waiting on the first.
        # 15 Dec (M47): its Serper lookup counts against the plan's month too.
        with provider_caps(self.s):
            got = preview_reads.read_live([preview], profile=self._profile(), week_left=week_left, now=self.now, cache=None)
        if preview.id in got.unread:
            # 22 Nov: a hunted link's only "summary" is its text, so one that couldn't be read is
            # not scored on it. It stays a preview, and nothing was counted against the day.
            where = preview.found_on.site if preview.found_on is not None else "its site"
            raise ApiError(
                422,
                "PREVIEW_UNREADABLE",
                f"WERA couldn't read {preview.title} on {where}: {got.unread[preview.id]}. It stays in the list; "
                "open its link yourself to read it.",
            )
        return got.jobs[0], bool(got.originals)

    def scored(self, job: Job, weights: FitWeights | None = None) -> ScoredJob:
        report = build_fit_report(
            job.id,
            self._evidence(job.id),
            job.posted_at,
            rough_only(job),  # MATCH-04: no description, or a job API's summary of one (21 Nov)
            weights or self._weights(),
            self.now,
            stale=self._stale_score(job),
        )
        return ScoredJob.model_validate(
            {
                **job.model_dump(),
                "fit": report.model_dump(),
                "urgency": urgency(job.posted_at, self.now),
                "liveness": liveness(job, self.now),
                "possiblyClosed": possibly_closed(job, self.now),
                "evergreen": evergreen(job, self.now),
            }
        )

    def nav_counts(self) -> NavCounts:
        self.settle()
        # 21 Dec (page speed): both counts in one statement. Each subquery names the account itself (see
        # `_job_counts`).
        jobs, review = self.s.execute(
            select(
                select(func.count()).select_from(JobRow).where(JobRow.user_id == self.account, JobRow.status == "new").scalar_subquery(),
                select(func.count())
                .select_from(ApplicationRow)
                .where(ApplicationRow.user_id == self.account, ApplicationRow.status == "ready_for_review")
                .scalar_subquery(),
            )
        ).one()
        return NavCounts(jobs=jobs or 0, review=review or 0, demo_mode=get_settings().wera_demo_mode)

    def list_jobs(
        self,
        status: str = "new",
        sort: str = "score",
        *,
        min_score: float = 0,
        channel: str | None = None,
        location: str | None = None,
        remote: str | None = None,
        possibly_closed: bool | None = False,
    ) -> list[ScoredJob]:
        """`possibly_closed`: False (the main list) leaves out jobs nothing has shown open for a
        week (LIFE-03), True lists only those, None lists both."""
        self.settle()
        weights = self._weights()
        rows = self.s.scalars(select(JobRow).where(JobRow.status == status)).all()
        # A job with no fit report is not ready for a ranked list — it is waiting for tomorrow's
        # scoring run (MATCH-05) or it failed. It is counted in `awaiting_score` rather than
        # dropped silently, because a job that vanishes with no explanation is its own bug.
        #
        # 3 Dec: the reports in one query and held, so `scored` finds each in the session. It looked
        # each up three times, with a round trip each: 348 queries and 15 s for 58 jobs on Supabase.
        fits = self._fit_rows([r.id for r in rows])
        items = [self.scored(self._job(r), weights) for r in rows if r.id in fits]
        items.sort(key=lambda j: j.posted_at or "", reverse=True)
        # MATCH-12: what the person's decisions have taught moves a job in the order — never its
        # total, which stays the explained fit (MATCH-04) — and the job says why it moved.
        if self.learned_ranking():
            learned = learning.learn(self.s, self.cv().version, self._profile())
            if learned.words or learned.pay_floor:
                for j in items:
                    j.learned = learning.adjust(j, learned)
        # 4 Dec (M15): a job in one of the person's industries (Job Type QA) moves up a little, with
        # its reason, on the order only — never `fit.total`, and no job is hidden for its industry.
        # The companies' tags in one query for the whole list, never one per job.
        from . import companies, persona

        prefs = persona.load(self.s)
        if prefs is not None and prefs.industries and items:
            tagged = companies.industries_of_jobs(self.s, items)
            for j in items:
                j.industry = persona.industry_rank(j, prefs.industries, tagged.get(j.id))
        if sort != "date":
            # Stable: ties stay newest-first.
            items.sort(
                key=lambda j: (
                    j.fit.total + (j.learned.adjustment if j.learned else 0) + (j.industry.adjustment if j.industry else 0)
                ),
                reverse=True,
            )
        loc = location.lower() if location else None
        return [
            j
            for j in items
            if j.fit.total >= min_score
            and (not channel or any(s.channel == channel for s in j.sources))
            and (not loc or loc in j.location.raw.lower())
            and (not remote or j.remote == remote)
            and (possibly_closed is None or j.possibly_closed == possibly_closed)
        ]

    def get_job(self, job_id: str) -> ScoredJob:
        return self.scored(self._job(self._job_row(job_id)))

    def get_job_status(self, job_id: str) -> str | None:
        """A job's status, or None for no such job — read from the column, without building it."""
        row = owned(self.s, JobRow, job_id)
        return row.status if row is not None else None

    def mark_seen(self, job_id: str) -> None:
        """SRCH-25: the person opened this job, so it is no longer new. Idempotent."""
        job = self._job(self._job_row(job_id))
        if job.seen_at is None:
            job.seen_at = iso(self.now)
            save_job(self.s, job)
            self.s.flush()

    def mark_all_seen(self) -> int:
        """Every new job, seen. Returns how many were new."""
        # The JSON column's own operators, not `func.json_extract`, which is SQLite's and doesn't
        # exist on Postgres. `as_string()` matters: SQLite renders a bare `data["seenAt"]` through
        # `json_quote`, which turns a missing key into the text 'null', so `IS NULL` never matched.
        # Both keys are left out of `data` when unset (`Opt`), so missing is SQL NULL either way.
        rows = self.s.scalars(
            select(JobRow).where(JobRow.data["foundBy"].as_string().is_not(None), JobRow.data["seenAt"].as_string().is_(None))
        ).all()
        for row in rows:
            job = self._job(row)
            job.seen_at = iso(self.now)
            save_job(self.s, job)
        self.s.flush()
        return len(rows)

    def sites(self) -> list[SiteOption]:
        return [
            SiteOption(
                domain=s.domain,
                name=s.name,
                reviewed=s.reviewed,
                countries=[c.upper() for c in s.countries],
                region=s.region,
                proposed=s.proposed,
                declined=s.declined_on is not None,
                discovered_on=s.discovered_on.isoformat() if s.discovered_on else None,
                matched=s.matched,
                robots_ok=s.robots_ok,
                examples=s.examples,
            )
            for s in sites()
        ]

    def places(self) -> list[PlaceOption]:
        """SRCH-11: every country a search can target, with the boards and APIs that cover it —
        within the markets (`markets.regions`), and any saved country outside them, unsearched.

        Read from the same gates a search uses (`Site.reviewed`, `feeds.skipped`), so a country
        never promises an API whose key is missing. Asked as an interactive search, which is
        the one that has a person for Careerjet; a scheduled run may skip it.
        """
        from ..domain.places import market_countries
        from ..sources import feeds

        person = feeds.Person(ip="", user_agent="")
        boards = [s for s in sites() if s.reviewed]
        markets = market_countries()
        # A region's main markets: the countries a job API covers, which a region's checkbox ticks.
        covered = {c.upper() for c in [*feeds.ADZUNA_COUNTRIES, *feeds.CAREERJET_LOCALES]}
        # 19 Dec: onboarding asks before any profile exists.
        profile = self._profile_or_none()
        saved = set(profile.countries) if profile else set()
        out: list[PlaceOption] = []
        for code, country in COUNTRIES.items():
            # The markets (17 Nov: Europe and North America), and a saved country outside them,
            # so the picker can name it and say it isn't searched.
            if code not in markets and code not in saved:
                continue
            out.append(
                PlaceOption(
                    code=code,
                    name=country.name,
                    region=country.region,
                    boards=[b.name for b in boards if code in {c.upper() for c in b.countries}],
                    feeds=[
                        f.name
                        for fid, f in feeds.FEEDS.items()
                        if feeds.skipped(fid, countries={code.lower()}, person=person) is None
                    ],
                    main=code in markets and code in covered,
                    searched=code in markets,
                )
            )
        return out

    # How many hidden jobs the Jobs screen is sent. A real profile filters thousands — one run
    # against 15 boards left 3,223 — and the screen shows a count and a sample, not all of them.
    HIDDEN_SHOWN = 50

    def _channel_summaries(self, stats: dict) -> list[ChannelSummary]:
        board, inbox, watch = stats["board"], stats["inbox"], stats["watchlist"]
        p = self._profile()
        board_sites = ", ".join(s.name for s in sites() if s.domain in p.sites)
        # A channel that has never run says so, rather than reporting a confident "0 results".
        return [
            ChannelSummary(
                channel="board_search",
                detail=f"Google via Serper · {board_sites}",
                stats=f"{board['queries']} queries · {board['results']} results · ran {_hhmm(board['ranAt'])}"
                if board["ranAt"]
                else "not run yet",
                enabled=p.channels.board_search,
            ),
            ChannelSummary(
                channel="email_alert",
                detail="Read-only · LinkedIn, Indeed and board alerts",
                stats=f"{inbox['emails']} emails · {inbox['jobs']} jobs · checked {self._minutes_ago(inbox['checkedAt'])}"
                if inbox["checkedAt"]
                else "not checked yet",
                enabled=p.channels.inbox,
            ),
            ChannelSummary(
                channel="watchlist",
                detail=f"{watch['companies']} companies · Greenhouse, Lever, Ashby",
                stats=f"{watch['newSinceYesterday']} new since yesterday" if watch["checkedAt"] else "not checked yet",
                enabled=p.channels.watchlist,
            ),
        ]

    def _active_run_ids(self) -> list[str]:
        return list(self.s.scalars(select(IntakeRunRow.id).where(IntakeRunRow.status == "running")))

    def shortlist_head(self) -> ShortlistHead:
        """21 Dec (page speed): the Jobs screen's head (`ShortlistHead`) — no settle, no job read."""
        return ShortlistHead(active_run_ids=self._active_run_ids(), channels=self._channel_summaries(channel_stats(self.s)))

    def shortlist_meta(self) -> ShortlistMeta:
        self.settle()
        stats = channel_stats(self.s)
        board, inbox, watch = stats["board"], stats["inbox"], stats["watchlist"]
        channels = self._channel_summaries(stats)
        # The previews the screen lists (following the switch), and of all previews how many are
        # outside the person's places. 3 Dec: read once for the list and both counts, which read
        # them all twice. Filtering the sorted list keeps `list_previews`' order: its sorts are stable.
        every = self.list_previews(outside=True)
        outside_places = self.previews_outside_places()
        listed = every if outside_places else [j for j in every if not j.outside_places]
        # 21 Dec (page speed): the counts in one statement, and the board's waiting jobs read once for both
        # the stale count (`stale_on_board`) and the queue (`list_awaiting_score`): the new jobs, newest
        # first, are what each of them read. Nothing to read when nothing is unscored and nothing scored.
        counts = self._job_counts()
        stale, awaiting = 0, []
        if counts.awaiting_score or counts.fit_reports:
            waiting, fits = self._needing_score(cv_version=self.cv().version, model=self.scoring_model())
            stale = sum(1 for j in waiting if j.id in fits)
            awaiting = [j for j in waiting if j.id not in fits][: self.HIDDEN_SHOWN]
        previews_total, previews_outside = len(listed), sum(1 for j in every if j.outside_places)
        return ShortlistMeta(
            found=FoundCounts(
                total=board["results"] + inbox["jobs"] + watch["newSinceYesterday"],
                board=board["results"],
                inbox=inbox["jobs"],
                watchlist=watch["newSinceYesterday"],
            ),
            channels=channels,
            hidden=[brief_job(j) for j in self.hidden_sample(limit=self.HIDDEN_SHOWN)],
            hidden_total=counts.hidden,
            near_misses=counts.near_misses,
            awaiting_score=counts.awaiting_score,
            stale_scores=stale,
            score_cap_message=self.score_cap_message() if self.score_allowance() == 0 else None,
            awaiting=[brief_job(j) for j in awaiting],
            find_more_size=wera().surface.max,
            snoozed=counts.snoozed,
            rejected=counts.rejected,
            active_run_ids=self._active_run_ids(),
            previews=[brief_job(j) for j in listed[: self.PREVIEWS_SHOWN]],
            previews_total=previews_total,
            previews_outside=previews_outside,
            show_previews_outside_places=outside_places,
            preview_cutoffs=PreviewCutoffs(strong=PREVIEW_STRONG, good=PREVIEW_GOOD),
        )

    def _minutes_ago(self, at: str) -> str:
        mins = js_round((self.now - parse_ms(at)) / MIN)
        if mins < 1:
            return "just now"
        if mins < 60:
            return f"{mins} min ago"
        return f"{js_round(mins / 60)} h ago"

    # ---- Gate 1 (G1-02, G1-05, MATCH-06, TRK-03) ----

    def decide(self, job_id: str, d: DecisionIn) -> ScoredJob | Job:
        """6 Dec: an approve on a job WERA holds only a job API's summary of looks for the
        employer's ad first (one lookup a day), then drafts from whatever it has — the ad if found,
        else the summary, the pack marked `from_summary` (`_mark_drafted_from`) so Review offers
        "Paste the full ad" to redraft. It no longer stops to ask: nearly every Adzuna, Careerjet and
        Jooble job did, and the question stood between the person and every pack."""
        self.settle()
        row = self._job_row(job_id)
        job = self._job(row)
        now = self.now
        # 21 Nov: approving a preview reads it first — a pack is drafted from the ad, and a
        # preview's is a job API's summary of it. Snoozing or rejecting one needs no read.
        if job.status == "preview" and d.action == "approve":
            read = self.read_preview(job_id)
            if read.job is None:
                raise ApiError(
                    409,
                    "HIDDEN_WHEN_READ",
                    f"WERA read the full ad and your profile hides it ({read.hidden_reason}), so nothing was approved.",
                )
            job = self._job(self._job_row(job_id))
            if job.description_status != "full":
                # 23 Nov (MATCH-04): the read was its lookup and found nothing, so it was scored on
                # its summary. 6 Dec: drafted from that summary, not asked about; noted, so "Find
                # the full ad" on the pack is the next lookup rather than a repeat of this one.
                self._note_lookup(job.id)
        elif job.status == "preview":
            job.status = "new"  # decided on as it is: a snooze wakes it as a preview (`settle`)
        elif d.action == "approve" and job.status == "new" and job.description_status != "full":
            # 23 Nov (MATCH-04): a lead scored on its summary (a floor's or a short search's) — one
            # lookup for the employer's ad first, read and re-scored if found. 6 Dec: not found,
            # drafted from the summary all the same.
            job = self.find_full_ad(job_id)
        # MATCH-11: what the job was when it was decided on, before the decision changes it — an
        # unhide clears the reason it was hidden for, which is the thing worth learning.
        before = self.scored_or_none(job)
        features = learning.features_of(job, before)
        # Deciding on a job is the surest sign it was looked at (SRCH-25).
        job.seen_at = job.seen_at or iso(now)

        if d.action == "unhide":
            if job.status != "hidden":
                raise ApiError(409, "INVALID_STATE", "Only hidden jobs can be unhidden.")
            job.status, job.hidden_reason = "new", None
        else:
            if job.status == "closed":
                # LIFE-02/03: closed by its date or a check — not something to spend a pack on.
                raise ApiError(409, "JOB_CLOSED", f"{job.title} at {job.company} has closed, so WERA won't draft for it.")
            if job.status != "new":
                raise ApiError(409, "INVALID_STATE", "This job has already been decided.")
            if d.action == "approve":
                self._assert_budget()
                dup = self._find_duplicate(job)
                if dup is not None and not d.force:
                    other = self._job(self._job_row(dup.job_id))
                    raise ApiError(
                        409,
                        "DUPLICATE_APPLICATION",
                        f"You already have an application for {other.title} at {other.company} "
                        f"({_human(dup.status)}, started {_day_month(dup.created_at)}).",
                    )
                job.status = "in_application"
                save_job(self.s, job)
                app_id = f"app-{job.id[4:]}-{self._next_id()}"
                self.create_application(app_id, job, status="drafting", created_at=iso(now))
                self._mark_drafted_from(app_id, job)
                self.started_application_id = app_id
            elif d.action == "snooze":
                job.status, job.snoozed_until = "snoozed", iso(now + (d.days or 1) * DAY)
            else:
                job.status = "rejected"
        save_job(self.s, job)
        self._record_decision(
            job_id,
            1,
            d.action,
            features,
            before,
            reason_code=d.reason_code,
            reason=d.reason,
            days=d.days,
            coded=d.action == "reject",
        )
        self.s.flush()
        logfire.info("Gate 1 {action} on {job_id}", action=d.action, job_id=job_id, job_status=job.status)
        GATE1_DECISIONS.add(1, {"action": d.action})
        if d.action == "approve":
            # 15 Dec (M46): the fit total rounded, never the job itself.
            total = round(before.fit.total) if before is not None else None
            capture("job_shortlisted", {"fit": total, "scored": before is not None}, session=self.s)
        # A preview snoozed or rejected unread (21 Nov) has no fit to report: the job as it is.
        return self.scored(job) if owned(self.s, FitReportRow, job.id) is not None else job

    # ---- summary-only jobs (23 Nov, MATCH-04) ----

    def _note_lookup(self, job_id: str) -> None:
        set_kv(self.s, f"{FULL_AD_LOOKUP_KEY}{job_id}", iso(self.now))

    def _looked_lately(self, job_id: str) -> bool:
        at = get_kv(self.s, f"{FULL_AD_LOOKUP_KEY}{job_id}")
        return bool(at) and self.now - parse_ms(str(at)) < DAY

    def look_for_full_ad(self, job: Job) -> Job | None:
        """One lookup for the employer's own ad and the read ladder on it (`previews.read_many`,
        the Serper lookup reserve), as for a preview; the job as read, or None. The job API's
        tracked link is never requested (SRCH-32), and the demo makes no request (DEMO-02)."""
        if get_settings().wera_demo_mode or not job.title or not job.company:
            return None
        from .plans import provider_caps

        week_left = max(0, self.firecrawl_week_cap() - self.credits_this_week())
        # 6 Dec: still no crawl cache, as on a preview's click (`_read_in_full`): it commits on its
        # own connection while the approve's transaction is open around this lookup.
        with provider_caps(self.s):  # 15 Dec (M47): the plan's Serper month
            got = preview_reads.read_live([job], profile=self._profile(), week_left=week_left, now=self.now, cache=None)
        if not got.originals or not got.jobs or got.jobs[0].description_status != "full":
            return None
        return got.jobs[0]  # under the job's own id and key (`previews.absorb`)

    def _rescore(self, job: Job) -> None:
        """A score on the ad now held (one `fit.score` call, counted towards the day like any). Not
        refused by the day's limit: it belongs to a pack the person asked for, whose tailoring reads
        the score's keywords. A failure keeps the old score, marked stale; the pack still reads the ad."""
        from ..nodes import fit

        evidence, _, code = fit.evidence_for(self.s, job, self.cv(), model=self.scoring_model(), now=self.now)
        if evidence is None:
            logfire.warn("Couldn't re-score {job_id} on its full ad: {code}", job_id=job.id, code=code)

    def find_full_ad(self, job_id: str, *, force: bool = False) -> Job:
        """The job read in full and re-scored if its employer's ad is found, else as it was. One
        lookup a day per job unless `force` (the Review screen's "Find the full ad"): asking twice
        in a minute finds nothing new."""
        job = self._job(self._job_row(job_id))
        if job.description_status == "full":
            return job
        if force or not self._looked_lately(job.id):
            read = self.look_for_full_ad(job)
            if read is not None:
                read.status, read.snoozed_until, read.hidden_reason = job.status, job.snoozed_until, job.hidden_reason
                save_job(self.s, read)
                self._rescore(read)
                self.s.flush()
                logfire.info("Found the full ad for {job_id}", job_id=job.id, via=job.via, url=read.apply_url)
                return self._job(self._job_row(job_id))
            self._note_lookup(job.id)
        return job

    def full_ad_or_ask(self, job_id: str) -> Job:
        """The Review screen's "Find the full ad" on a pack drafted from a summary: the job read in
        full, or `FullAdNeeded` — 6 Dec: the one place left that asks, since the person asked to look."""
        job = self.find_full_ad(job_id, force=True)
        if job.description_status != "full":
            raise FullAdNeeded(job.title, job.company)
        return job

    def refresh_keywords(self, job_id: str) -> bool:
        """4 Dec (M10): a job whose keywords were read before today's extraction (`fit.EXTRACT_VERSION`)
        has them read again (`fit.refresh_keywords`, one fast call; its score stays), so a
        regenerated pack is measured against capabilities and grouped alternatives, not the old
        vendor list. False when its keywords are current, or it has no score to refresh."""
        from ..nodes import fit

        if owned(self.s, FitReportRow, job_id) is None:
            return False
        done = fit.refresh_keywords(self.s, self._job(self._job_row(job_id)), self.cv())
        self.s.flush()
        return done

    def take_pasted_ad(self, job_id: str, text: str) -> Job:
        """The full ad, pasted (`POST /jobs/{id}/description`): checked as a pasted import is
        (`manual.checked_paste`), kept as the description — untrusted text, like every post — and
        re-scored. The job's title, company and link stay as they are."""
        from ..sources import manual

        job = self._job(self._job_row(job_id))
        job.description_md = manual.checked_paste(text, self.cv())
        job.description_status, job.description_source = "full", "pasted"
        save_job(self.s, job)
        self._rescore(job)
        self.s.flush()
        return self._job(self._job_row(job_id))

    def open_application(self, job_id: str) -> ApplicationRow | None:
        """The job's application that isn't discarded, if it has one."""
        return self.s.scalars(
            select(ApplicationRow)
            .where(ApplicationRow.job_id == job_id, ApplicationRow.status != "discarded")
            .order_by(ApplicationRow.created_at.desc())
        ).first()

    def _mark_drafted_from(self, app_id: str, job: Job) -> None:
        """Whether this draft of the pack read the ad or only a summary of it — kept, because the job
        can be read in full later (a search finds its ad) without the pack being redrafted."""
        set_kv(self.s, f"{FROM_SUMMARY_KEY}{app_id}", job.description_status != "full")

    def _from_summary(self, app: ApplicationRow, job: Job, marks: dict[str, Any] | None = None) -> bool:
        """`marks`: the from-summary marks already read, by key (`list_applications`)."""
        if app.status == "drafting":
            return False
        key = f"{FROM_SUMMARY_KEY}{app.id}"
        marked = marks.get(key) if marks is not None else get_kv(self.s, key)
        # Packs drafted before 23 Nov carry no mark: the job as it is says.
        return bool(marked) if marked is not None else job.description_status != "full"

    def summary_packs(self) -> list[tuple[ApplicationRow, Job]]:
        """`wera packs from-summary`: every pack drafted from a summary, newest first."""
        rows = self.s.scalars(select(ApplicationRow).where(ApplicationRow.status != "discarded")).all()
        out = [(app, self._job(self._job_row(app.job_id))) for app in rows]
        return sorted([(a, j) for a, j in out if self._from_summary(a, j)], key=lambda p: p[0].created_at, reverse=True)

    def _record_decision(
        self,
        job_id: str,
        gate: int,
        decision: str,
        features: dict[str, Any],
        before: ScoredJob | None,
        *,
        reason_code: str | None = None,
        reason: str | None = None,
        days: int | None = None,
        coded: bool = False,
    ) -> None:
        """One row in `decisions`, with what MATCH-11 learns from: the coded reason, the CV it was
        decided against, the fit, and the job's features as they were."""
        code = learning.reason_code(reason_code, reason) if coded else None
        # 20 Dec (0036): the ad as `fit.score` reads it, and its corpus posting.
        job_row = owned(self.s, JobRow, job_id)
        description = ((job_row.data or {}).get("descriptionMd") if job_row else None) or None
        # The note is what the person wrote; a preset's own text is the code, not a note.
        written = reason if reason and reason.strip() not in learning.REASON_FROM_NOTE else None
        self.s.add(
            DecisionRow(
                job_id=job_id,
                gate=gate,
                decision=decision,
                note=written or (f"{days}d" if days else None),
                decided_at=iso(self.now),
                reason_code=code,
                cv_version=self.cv().version,
                fit_total=before.fit.total if before else None,
                features=features,
                posting_id=job_row.posting_id if job_row else None,
                ad=description[: wera().job_description_limit] if description else None,
            )
        )

    def _find_duplicate(self, job: Job) -> ApplicationRow | None:
        def norm(s: str) -> str:
            return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()

        for app in self.s.scalars(select(ApplicationRow).where(ApplicationRow.status != "discarded")).all():
            other_row = owned(self.s, JobRow, app.job_id)
            if other_row is None:
                continue
            if other_row.dedupe_key == job.dedupe_key:
                return app
            recent = self.now - parse_ms(app.created_at) <= 90 * DAY
            if recent and norm(other_row.company) == norm(job.company) and norm(other_row.title) == norm(job.title):
                return app
        return None

    def _assert_budget(self) -> None:
        # COST-01: every model call checks the weekly budget first.
        from ..llm.gateway import weekly_limit

        s = self._settings()
        limit = weekly_limit(self.s, s)
        if s["spentThisWeekUsd"] >= limit:
            # Hosted, an account's budget can't be raised past the platform's (8 Dec, M31).
            raise_it = " Raise it in Settings to keep going." if limit >= float(s["weeklyBudgetUsd"]) else ""
            raise ApiError(402, "BUDGET_REACHED", f"This week's model budget (${limit:.2f}) is used up.{raise_it}")

    # ---- Manual import (ATS-04) ----

    def import_job(self, *, url: str | None = None, text: str | None = None) -> ScoredJob:
        """ATS-04. A real install fetches the posting it was given; the demo makes one up,
        because a demo that reached out to a job board would not be a demo (DEMO-02)."""
        if not get_settings().wera_demo_mode:
            return self._import_live(url=url, text=text)
        return self._import_demo(url=url, text=text)

    def _import_live(self, *, url: str | None, text: str | None) -> ScoredJob:
        """The real thing: fetch or take the posting, then score it like any other job.

        An imported job is scored straight away — the person asked for this one by name, so the
        model call is the point of the click rather than a cost they didn't choose. Scoring that
        fails takes the import with it: a job on the list with no fit would never be scored
        later (a run only scores what that run found), so a clear failure beats a job that sits
        there unranked for good.
        """
        from ..llm.gateway import MESSAGES
        from ..nodes import fit
        from ..sources import manual

        job = manual.imported(url=url, text=text, now=self.now)
        existing = self.s.scalars(select(JobRow).where(JobRow.dedupe_key == job.dedupe_key)).first()
        if existing is not None:
            raise ApiError(409, "ALREADY_KNOWN", f"WERA already has this job: {existing.title} at {existing.company}.")

        job.found_by = FoundBy(channel="manual", at=iso(self.now))
        save_job(self.s, job, None, [], created_at=iso(self.now))
        evidence, _, code = fit.evidence_for(self.s, job, self.cv(), model=self._settings()["models"]["scoring"], now=self.now)
        if evidence is None:
            raise ApiError(
                424,
                code or "SCORE_FAILED",
                f"WERA read the job but couldn't score it, so nothing was added. "
                f"{MESSAGES.get(code or '', 'Try again in a moment.')}",
            )
        self.s.flush()
        return self.scored(job)

    def _import_demo(self, *, url: str | None = None, text: str | None = None) -> ScoredJob:
        cv = self.cv()
        job_id = f"job-import-{self._next_id()}"

        if url is not None:
            # Checked before any request is built, so a LinkedIn URL never leaves this function.
            if is_linkedin_url(url):
                raise ApiError(
                    422,
                    "LINKEDIN_NOT_FETCHED",
                    "WERA never opens LinkedIn links. Open the job on LinkedIn and paste its description instead.",
                )
            parsed = urlparse(url.strip())
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                raise ApiError(422, "BAD_URL", "That doesn't look like a link. Paste the full address, starting with https://")
            ats = _parse_ats_url(parsed.hostname, parsed.path)
            host = re.sub(r"^www\.|^careers\.|^jobs\.", "", parsed.hostname, count=1)
            company = title_case(ats["boardToken"]) if ats else title_case(host.split(".")[0])
            seed = {
                "id": job_id,
                "title": "Graduate Platform Engineer",
                "company": company,
                "city": "London",
                "country": "United Kingdom",
                "remote": "hybrid",
                "postedDaysAgo": 2,
                "seniority": "graduate",
                "description": f"## {company}\n{company} is building developer tooling for teams that ship LLM features.\n\n"
                "## The role\nPython and TypeScript services, REST APIs and internal tools, working with the platform team.\n\n"
                "## You have\n- Python or TypeScript\n- REST APIs and PostgreSQL\n- Interest in LLMs and agents",
                "ats": ats,
                "applyUrl": url.strip() if parsed.path else url.strip() + "/",
                "sources": [{"channel": "manual", "detail": f"{ats['vendor']}:{ats['boardToken']}" if ats else parsed.hostname}],
                "evidence": _quick_evidence(
                    cv,
                    "Python TypeScript REST APIs PostgreSQL LLMs Agents",
                    "Python and TypeScript services, REST APIs and internal tools",
                ).model_dump(),
            }
        else:
            body = text or ""
            lines = [ln.strip() for ln in body.split("\n") if ln.strip()]
            title = re.sub(r"^#+\s*", "", lines[0])[:80]
            # "…at Acme Robotics." — capitalised words on the same line, without the full stop.
            at_line = re.search(r"\bat[ \t]+([A-Z][\w&.-]*(?:[ \t]+[A-Z][\w&.-]*){0,3})", body, re.ASCII)
            company = (
                at_line.group(1).rstrip(".,")
                if at_line
                else (re.sub(r"^#+\s*", "", lines[1]) if len(lines) > 1 and len(lines[1]) < 40 else "Unknown company")
            )
            quote = next((ln for ln in lines if len(ln) > 40 and not ln.startswith("#")), None)
            quote = quote[:90] if quote else title
            seed = {
                "id": job_id,
                "title": title,
                "company": company,
                "city": "London",
                "country": "United Kingdom",
                "remote": None,
                "postedDaysAgo": 0,
                "description": body,
                "sources": [{"channel": "manual", "detail": "pasted-text"}],
                "evidence": _quick_evidence(cv, body, quote).model_dump(),
            }

        job, evidence, questions = seed_to_job(seed, self.now)
        job.first_seen = iso(self.now)
        existing = self.s.scalars(select(JobRow).where(JobRow.dedupe_key == job.dedupe_key)).first()
        if existing is not None:
            raise ApiError(409, "ALREADY_KNOWN", f"WERA already has this job: {existing.title} at {existing.company}.")
        job.found_by = FoundBy(channel="manual", at=iso(self.now))
        save_job(self.s, job, evidence, questions, created_at=iso(self.now), cv_version=cv.version, cv_hash=self.cv_fingerprint())
        self.s.flush()
        return self.scored(job)

    # ---- Applications and Gate 2 (G2-01…05, TRK-01…02) ----

    def create_application(
        self, app_id: str, job: Job, *, status: str, created_at: str, note: str | None = None, **fields: Any
    ) -> ApplicationRow:
        """The row only. The documents arrive from the application graph, node by node."""
        row = ApplicationRow(
            id=app_id,
            job_id=job.id,
            status=status,
            created_at=created_at,
            draft_started_at=created_at,
            draft_step="cv" if status == "drafting" else None,
            change_note=note,
            **fields,
        )
        self.s.add(row)
        self.s.flush()
        return row

    # ---- what the application graph's nodes call ----

    def pack_input(self, job_id: str, *, note: str | None = None) -> PackInput:
        """Everything a writing node needs, read fresh from the database."""
        job = self._job(self._job_row(job_id))
        return PackInput(
            job=job,
            evidence=self._evidence(job_id),
            questions=list(self._job_row(job_id).questions),
            cv=self.cv(),
            cv_pages=self._settings()["cvPages"],
            note=note,
            # LTR-06: so the letter's company paragraph has something true to connect to.
            profile=self.get_profile(),
        )

    def set_draft_step(self, app_id: str | None, step: str) -> None:
        """Records which document is being drafted (PERF-03).

        The graph commits this on its own before the model call, so a screen polling in another
        request sees the step that is running — not the one that just finished.
        """
        app = self._app_row(_required(app_id))
        app.draft_step = step
        app.draft_started_at = app.draft_started_at or iso(self.now)
        self.s.flush()

    def draft_input(self, app_id: str | None, *, note: str | None) -> PackInput:
        """What a writing step needs, with the person's own change note if they left one."""
        app = self._app_row(_required(app_id))
        inp = self.pack_input(app.job_id, note=note or app.change_note)
        if self.has_document(app.id, "analysis"):
            inp.analysis = self.load_document(app.id, "analysis", JobAnalysis)
        if self.has_document(app.id, "company"):
            inp.brief = self.load_document(app.id, "company", CompanyBrief)
        return inp

    def save_document(self, app_id: str | None, kind: str, document: Any) -> None:
        """One document, as a new version (G2-02); earlier versions stay."""
        if kind == "cv":
            self._assert_verbatim(document)
        self._save_document(_required(app_id), kind, document.model_dump(mode="json"))

    def _assert_verbatim(self, doc: Any) -> None:
        """TAIL-01, enforced where it can't be bypassed: a tailored CV says only what the master
        CV says, word for word.

        `cv.tailor` returns ids and `nodes.tailor` copies the text, so this should be impossible
        to violate — which is the reason to check it here rather than only in a test. The property
        that stops a CV drifting is worth more than the code that currently provides it, and the
        next person to touch the tailor node gets a failure at the save instead of a subtly
        different CV every run.

        Three exemptions, all correct: a line the person edited themselves is theirs to write
        (G2-02), a line with no sources is the empty summary of a CV that has none, and a line
        marked `composed` was written from its sources rather than copied from one of them.

        That third case is the professional profile of a CV whose master has no summary (TAIL-07)
        and, since 22 Nov, a bullet the CV-for-ATS optimiser reworded to carry a keyword its cited
        lines back (ATSC-10, `nodes.ats_optimise`) — TAIL-01 relaxed, deliberately and for those
        two only, and the person sees every reworded bullet beside its original. Both are exempted
        from *this* check and no other: `check_cited` still holds them to the lines they cite,
        which is the check that fits prose — "is this carried by its sources" rather than "is this
        a copy of its source" — and the optimiser adds its own keyword rule on top. A selected
        bullet that drifts by a character still fails here, which is the property this function
        exists to defend; `composed` is set only by WERA's own code, never by a model's reply.
        """
        lines = cv_line_index(self.cv())
        items = [doc.summary, *(b for s in doc.sections for i in s.items for b in i.bullets)]
        for item in items:
            if item.edited_by_user or item.composed or not item.source_ids:
                continue
            source = lines.get(item.source_ids[0])
            if source is None or item.text != source["text"]:
                raise ApiError(
                    500,
                    "CV_DRIFTED",
                    "A tailored CV line doesn't match the master CV line it cites. Nothing was saved.",
                )

    def save_answers(self, app_id: str | None, items: list[AnswerItem]) -> None:
        self._save_document(_required(app_id), "answers", {"items": [a.model_dump(mode="json") for a in items]})

    def _save_document(self, app_id: str, kind: str, content: dict[str, Any]) -> None:
        current = (
            self.s.scalar(
                select(func.max(DocumentRow.version)).where(DocumentRow.application_id == app_id, DocumentRow.kind == kind)
            )
            or 0
        )
        self.s.add(DocumentRow(application_id=app_id, kind=kind, version=current + 1, content=content, created_at=iso(self.now)))
        self.s.flush()

    def has_document(self, app_id: str | None, kind: str) -> bool:
        found = self.s.scalar(
            select(DocumentRow.version).where(DocumentRow.application_id == _required(app_id), DocumentRow.kind == kind).limit(1)
        )
        return found is not None

    def load_document[T](self, app_id: str | None, kind: str, model: type[T]) -> T:
        row = self.s.scalars(
            select(DocumentRow)
            .where(DocumentRow.application_id == _required(app_id), DocumentRow.kind == kind)
            .order_by(DocumentRow.version.desc())
            .limit(1)
        ).first()
        if row is None:
            raise ApiError(409, "INVALID_STATE", f"This application has no {kind} yet.")
        return model.model_validate(row.content)  # type: ignore[attr-defined]

    def mark_ready(self, app_id: str | None) -> None:
        """The pack is drafted and Gate 2 is waiting on a person."""
        app = self._app_row(_required(app_id))
        # 15 Dec (M46): a redraft (Request changes) is counted apart from a first pack.
        redraft = app.status == "changes_requested" or bool(app.change_note)
        app.status, app.draft_step, app.change_note = "ready_for_review", None, None
        self.s.flush()
        capture("pack_generated", {"redraft": redraft}, session=self.s)

    def clear_draft_step(self, app_id: str | None) -> None:
        self._app_row(_required(app_id)).draft_step = None
        self.s.flush()

    def mark_draft_failed(self, job_id: str, code: str, message: str) -> None:
        """Drafting stopped. The job goes back on the shortlist so the person can retry, and the
        reason is kept on the application rather than lost in a log."""
        app = self.s.scalars(
            select(ApplicationRow)
            .where(ApplicationRow.job_id == job_id, ApplicationRow.status == "drafting")
            .order_by(ApplicationRow.created_at.desc())
            .limit(1)
        ).first()
        if app is None:
            return
        app.status, app.draft_step = "changes_requested", None
        app.notes = f"{message} ({code})"
        self.s.flush()

    # ---- what the intake graph's steps call ----

    def weights(self) -> FitWeights:
        return self._weights()

    def fit_bar(self, totals: Iterable[tuple[str, float]], *, apply: bool = True) -> list[tuple[Job, float]]:
        """MATCH-01 after scoring (19 Nov): each `new` job in `totals` scored under
        `surface.min_fit`, hidden with its score as the reason. Returns them with their totals.

        Never a job the person brought back from hiding, which stays where they put it, and never
        one they are acting on (only `new` jobs). Unhide brings one back like any hidden job.

        6 Dec (M22): and the other way. A job the bar hid, re-scored against a new CV (scope `"cv"`),
        comes back to the board when it now clears the bar, and otherwise keeps its place with its
        new score in the reason. Only with `apply`, and only a job the bar itself hid.
        """
        bar = wera().surface.min_fit
        totals = list(totals)
        if apply:
            self._lift_fit_hidden(totals, bar)
        if not bar:
            return []
        unhidden = set(self.s.scalars(select(DecisionRow.job_id).where(DecisionRow.decision == "unhide")).all())
        under: list[tuple[Job, float]] = []
        for job_id, total in totals:
            if total >= bar or job_id in unhidden:
                continue
            row = owned(self.s, JobRow, job_id)
            if row is None or row.status != "new":
                continue
            job = self._job(row)
            if apply:
                job.status, job.hidden_reason = "hidden", filters.fit_below(total, bar)
                save_job(self.s, job)
            under.append((job, total))
        self.s.flush()
        return under

    def _lift_fit_hidden(self, totals: list[tuple[str, float]], bar: float) -> None:
        """`fit_bar`'s way back (6 Dec, M22): each job here that the bar hid, back on the board when
        its new total clears it (or the bar is off), else its reason rewritten with the new total."""
        lifted = 0
        for job_id, total in totals:
            row = owned(self.s, JobRow, job_id)
            if row is None or row.status != "hidden":
                continue
            job = self._job(row)
            if not (job.hidden_reason or "").startswith(filters.FIT_BELOW):
                continue
            if not bar or total >= bar:
                job.status, job.hidden_reason = "new", None
                lifted += 1
            else:
                job.hidden_reason = filters.fit_below(total, bar)
            save_job(self.s, job)
        if lifted:
            logfire.info("Brought back {count} job(s) a new CV lifted over the fit bar", count=lifted)

    def apply_fit_bar(self, *, apply: bool = False) -> list[tuple[Job, float]]:
        """The fit bar over the shortlist as it is: what a list saved before 19 Nov keeps under it.
        A stale score is left alone — it was judged against something that has since changed."""
        listed = self.list_jobs("new")
        return self.fit_bar([(j.id, j.fit.total) for j in listed if not j.fit.stale], apply=apply)

    def known_apply_urls(self) -> set[str]:
        """Every apply URL WERA already has, so a search doesn't scrape them again (SRCH-05).

        **Canonicalised**, because the raw string isn't the posting's identity. This compared raw
        strings while `dedupe.dedupe_key` compares `canonical_url`, so the same vacancy arriving
        with a `?utm_source=` tag, a `www.`, or a trailing slash read as a URL WERA had never
        seen: 5 credits to re-scrape it, and — worse — a fresh sighting that refreshed the job's
        `last_seen`, which is the clock NORM-07 archives on.
        """
        urls: set[str] = set()
        # 3 Dec: the one field, read out of the JSON by the database. Every row whole was 29 MB and
        # 12 s from Supabase, twice a search.
        # 9 Dec: from `brief` on Postgres (`db.light`): reading it out of `data` still unpacked every
        # row's whole JSON, 7.7 s for 13k jobs on 10 Dec.
        for raw in self.s.scalars(select(light_field(self.s, "applyUrl")).select_from(JobRow)):
            url = dedupe.canonical_url(raw)
            if url:
                urls.add(url)
        return urls

    def ats_by_job(self) -> dict[str, Ats]:
        """Job id → ATS identity, for every open job that has one (ATS-03, ATS-06).

        Renamed from `watchlist_ats_by_job`, which it never was: it is keyed on a job *having* an
        ATS identity, not on where the job came from. The old name is why ATS-06 reads as a new
        feature — the data to close an email-resolved or manually imported job has been here all
        along, and only `fetch_all`'s watchlist-shaped input stopped it being used.
        """
        out: dict[str, Ats] = {}
        # 3 Dec: the id and the `ats` object only, not every open job whole (10 s from Supabase).
        for job_id, ats in self.s.execute(
            select(JobRow.id, JobRow.data["ats"]).where(JobRow.status.not_in(("closed", "archived")))
        ).all():
            if ats:
                out[job_id] = Ats.model_validate(ats)
        return out

    # Statuses the lifecycle sweep may touch. A job someone is applying to keeps its job whatever
    # a board says (the `close_jobs` rule), and the two terminal states are already terminal.
    RECHECKABLE = ("new", "shortlisted")

    def recheck_candidates(self, limit: int) -> list[Job]:
        """Which open jobs to ask about this sweep, worst-informed first (SRCH-13).

        Ordered so a cap spends its budget where WERA knows least: never asked before anything
        else, then longest since it was asked. Sorted in Python because `last_checked_at` lives in
        `JobRow.data` rather than a column — the same reason `known_apply_urls` scans.
        """
        rows = self.s.scalars(select(JobRow).where(JobRow.status.in_(self.RECHECKABLE))).all()
        # Never a job API's tracked link (SRCH-32, 21 Nov): a preview read without its original
        # keeps that link for the person to open, and checking it would be a click an advertiser
        # pays for. Such a job's liveness stays unverified, which is what it is.
        jobs = [job for row in rows if not normalise.is_tracked_link((job := self._job(row)).apply_url)]
        jobs.sort(key=lambda j: (j.last_checked_at is not None, j.last_checked_at or ""))
        return jobs[:limit]

    def record_liveness(self, job_id: str, *, confirmed: bool) -> None:
        """One job's re-check result. `confirmed` is the only thing that is evidence of openness.

        An unconfirmed job is *flagged, not hidden* (MATCH-10): nothing here touches `status`,
        `hidden_reason` or the fit, so the job keeps its place on the shortlist and the screen
        says when it was last confirmed. Inconclusive is not evidence of withdrawal.
        """
        row = owned(self.s, JobRow, job_id)
        if row is None:
            return
        job = self._job(row)
        job.last_checked_at = iso(self.now)
        if confirmed:
            job.last_confirmed_at = job.last_checked_at
        save_job(self.s, job)
        self.s.flush()

    def archive_stale(self, after_days: int) -> int:
        """NORM-07: archive non-watchlist jobs nobody has seen for `after_days`.

        **The clock is `max(last_seen, last_confirmed_at)`, and that is not a refinement — a plain
        `last_seen` sweep would archive every board-search job on day 30, including ones confirmed
        open that morning.** `firecrawl_search.search` drops a hit whose URL is already known
        *before* scraping it (SRCH-05), so a stored board-search job is never re-sighted and its
        `last_seen` is frozen at the day it was found. `last_seen` measures WERA's attention;
        `last_confirmed_at` measures the vacancy, and only the second can clear a job of being
        stale. This is why the liveness check had to land first.

        Watchlist-sourced jobs are excluded, as NORM-07 says: ATS-03 governs those from their
        employer's own feed, and a timer would fight it.
        """
        cutoff = self.now - after_days * 24 * 60 * 60 * 1000
        archived = 0
        # Previews too (21 Nov), like any board-search job: a lead no search has listed for
        # `after_days` has most likely closed. They are never re-checked (`recheck_candidates`), so
        # `last_seen` — the last search that listed them — is the only clock they have.
        for row in self.s.scalars(select(JobRow).where(JobRow.status.in_((*self.RECHECKABLE, "preview")))).all():
            job = self._job(row)
            if any(s.channel == "watchlist" for s in job.sources):
                continue
            latest = _latest_ms(job.last_seen, job.last_confirmed_at)
            # An unreadable or missing date is never a reason to archive: the sweep acts on
            # evidence that time has passed, and it has none here.
            if latest is None or latest > cutoff:
                continue
            job.status = "archived"
            save_job(self.s, job)
            archived += 1
        self.s.flush()
        return archived

    def close_jobs(self, job_ids: list[str]) -> int:
        """ATS-03: the vacancy is gone, so the job is closed — not deleted. An application
        already in flight keeps its job."""
        closed = 0
        for job_id in job_ids:
            row = owned(self.s, JobRow, job_id)
            if row is None or row.status in ("in_application", "closed", "archived"):
                continue
            job = self._job(row)
            job.status = "closed"
            # LIFE-01: when, not just whether. Without this the Jobs screen can say a job is
            # closed but never "closed three days ago", and nothing can tell a job closed this
            # morning from one closed a month ago.
            job.closed_at = iso(self.now)
            job.last_checked_at = job.closed_at
            save_job(self.s, job)
            closed += 1
        self.s.flush()
        return closed

    def upsert_jobs(
        self, jobs: list[Job], *, run_ids: dict[str, str] | None = None, posting_ids: Mapping[str, int] | None = None
    ) -> tuple[list[Job], set[str]]:
        """Saves a run's jobs. Returns `(as stored, the ids that are new)`.

        `posting_ids` (9 Dec, M34): a job's id or dedupe key → the corpus posting it was matched from,
        written onto its row (`jobs.posting_id`), new or already saved.

        A job WERA already had keeps its own id, status and decisions — a second sighting is a
        new source and a fresher `lastSeen`, not a new job (SCH-02). The stored jobs come back
        because a merged sighting takes the id it already had, and anything downstream (a fit
        report, for one) has to point at that id and not at the one this run invented.

        A new job is tagged with the run that found it (SRCH-25, `found_by`); a re-sighting keeps
        the tag it already had, so a job doesn't turn "new" again because another run saw it.
        `run_ids` maps a channel to its intake run.
        """
        new_ids: set[str] = set()
        stored: list[Job] = []
        runs = run_ids or {}
        # "Find more" searches the boards under its own run, keyed `score_more`, while what it
        # finds is a `board_search` sighting — so the lookup by channel missed and its jobs were
        # saved with no run (14 Nov): no "New" tag, no origin label. One run in play is the run.
        only_run = next(iter(runs.values())) if len(set(runs.values())) == 1 else None
        # An index of what is saved, not the rows: decoding every job's JSON on each upsert (2,384
        # of them after one watchlist run) held the GIL for seconds and froze the request loop
        # (14 Nov). Rows are loaded only when one is a candidate.
        index = self.s.execute(select(JobRow.id, JobRow.dedupe_key, JobRow.company, JobRow.title)).all()
        by_key: dict[str, str] = {key: job_id for job_id, key, _, _ in index if key}
        # NORM-06 against what is saved, not only within the batch: the same job found on another
        # site (bebee's copy, then the employer's own posting via Adzuna) is one job, not two.
        by_company: dict[str, tuple[list[str], list[str]]] = {}
        # By employer: an agency's repost naming the employer in its title is indexed under the
        # employer, with that name off the title, so it meets the employer's own posting (20 Nov).
        # 20 Dec (Phase 2): ids and normalised bare titles side by side, each title normalised once.
        for job_id, _, company, title in index:
            ids, titles = by_company.setdefault(dedupe.employer_key(company, title), ([], []))
            ids.append(job_id)
            titles.append(dedupe.normalise_title(dedupe.bare_title(company, title)))
        # 3 Dec: every row the batch can match by id or key, in one query per 500, held here. A
        # `session.get` per job was a round trip each (~45 ms to Supabase): 3,700 feed jobs spent
        # minutes in it. Holding them matters too, since the session forgets a row nobody holds.
        rows = self._rows_by_id([*{j.id for j in jobs}, *{by_key[j.dedupe_key] for j in jobs if j.dedupe_key in by_key}])
        # Rows the bookkeeping fields alone moved on, written in one statement at the end.
        touched: dict[str, tuple[JobRow, dict[str, Any]]] = {}

        def row_for(job_id: str) -> JobRow | None:
            if job_id not in rows:
                rows[job_id] = owned(self.s, JobRow, job_id)  # outside the batch: a copy's candidate
            return rows[job_id]

        # 20 Dec (Phase 2): a copy's candidates are loaded per employer in one query, and each saved row
        # is built as a `Job` once per save, not once per new job it is compared with. The cache checks
        # the row's data is the same object, so a row this save rewrote is built again.
        built: dict[str, tuple[Any, Job]] = {}

        def prefetch(job_ids: list[str]) -> None:
            missing = [job_id for job_id in job_ids if job_id not in rows]
            if missing:
                rows.update(self._rows_by_id(missing))

        def job_for(row: JobRow) -> Job:
            held = built.get(row.id)
            if held is None or held[0] is not row.data:
                held = built[row.id] = (row.data, self._job(row))
            return held[1]

        def posting_of(job: Job) -> int | None:
            if not posting_ids:
                return None
            return posting_ids.get(job.id) or posting_ids.get(job.dedupe_key)

        for job in jobs:
            existing = (
                row_for(job.id)
                or (row_for(by_key[job.dedupe_key]) if job.dedupe_key in by_key else None)
                or self._copy_of(job, by_company, row_for, prefetch=prefetch, job_for=job_for)
            )
            if existing is None:
                if job.found_by is None and job.sources:
                    channel = job.sources[0].channel
                    job.found_by = FoundBy(run_id=runs.get(channel) or only_run, channel=channel, at=iso(self.now))
                row = _fill_row(self.s, None, job, [])
                row.posting_id = posting_of(job)
                rows[job.id] = row
                new_ids.add(job.id)
                stored.append(job)
                by_key[job.dedupe_key] = job.id
                ids, titles = by_company.setdefault(dedupe.employer_key(job.company, job.title), ([], []))
                ids.append(job.id)
                titles.append(dedupe.normalise_title(dedupe.bare_title(job.company, job.title)))
                continue
            if existing.status == "preview" and job.status != "preview":
                # 21 Nov: a preview's own posting, read — by "Read the full ad", by "Find more",
                # or found again by a later search. The posting's words win over the job API's
                # summary of them, and it joins the shortlist (or the hidden list, by the
                # filters); the preview's id, run and match stay (`previews.absorb`).
                from ..sources.previews import absorb

                merged = absorb(self._job(existing), job)
                # 22 Nov: and it is found by the search that read it — saved as a preview by an
                # earlier run, it is new to the person now, so "Just found" and "Found by this
                # search" show it and the run counts it (on 22 Nov eight read previews kept the
                # earlier run, and the search that read them said it found 1). With no run (the
                # person's own "Read the full ad"), the run that saved it stays; either way it is
                # unseen again, so it is "New".
                channel = job.sources[0].channel if job.sources else None
                run_id = (runs.get(channel) if channel else None) or only_run
                if channel is not None and (run_id is not None or merged.found_by is None):
                    merged.found_by = FoundBy(run_id=run_id, channel=channel, at=iso(self.now))
                merged.seen_at = None
                new_ids.add(existing.id)
            else:
                merged = dedupe.merge_sources(self._job(existing), job)
            merged.last_seen = iso(self.now)
            # LIFE-03: an employer's own feed listing the job today is a live answer that it is
            # open. A board card is not — it may be the crawl cache's copy from two days ago.
            if job.sources and job.sources[0].channel == "watchlist":
                merged.last_confirmed_at = iso(self.now)
            # The link may have moved to the employer's own; the key follows it, so the next
            # sighting of that link finds this job by key. Unless another row already holds it.
            key = dedupe.key_for(merged)
            if key != merged.dedupe_key and key not in by_key:
                by_key.pop(merged.dedupe_key, None)
                merged.dedupe_key = key
                by_key[key] = existing.id
            data = current_view(merged).model_dump(mode="json")
            patch = self._bookkeeping_only(existing, merged, data)
            if patch is None:
                touched.pop(existing.id, None)  # the full write carries it
                _fill_row(self.s, existing, merged, None, data)
            elif patch:
                # The row in memory reads as the database will once `_touch_jobs` has run, without
                # being marked changed: a later sighting in this batch merges into what it says.
                set_committed_value(existing, "data", {**existing.data, **patch})
                touched[existing.id] = (existing, {**touched.get(existing.id, (None, {}))[1], **patch})
            posting_id = posting_of(job)
            if posting_id is not None and existing.posting_id != posting_id:
                existing.posting_id = posting_id  # after the bookkeeping check, which reads unwritten changes
            stored.append(merged)
        self._touch_jobs(touched.values())
        self.s.flush()
        return stored, new_ids

    def _rows_by_id(self, ids: list[str]) -> dict[str, JobRow | None]:
        """The account's job rows for `ids`, loaded `ID_CHUNK` at a time; None for an id it has no
        row for (3 Dec). The dict holds the rows, so the session keeps them while it is in use."""
        found: dict[str, JobRow | None] = dict.fromkeys(ids)
        for chunk in _chunks(list(found)):
            for row in self.s.scalars(select(JobRow).where(JobRow.id.in_(chunk))):
                found[row.id] = row
        return found

    @staticmethod
    def _bookkeeping_only(row: JobRow, job: Job, data: dict[str, Any]) -> dict[str, Any] | None:
        """What a re-sighting changes on a saved row, when that is only `BOOKKEEPING` (3 Dec).

        Returns those fields' new values (`{}` when not even they moved), or None when anything else
        differs — a column, any other part of the job, or a bookkeeping field taken away — or the
        row has changes of its own not yet written: those rows are written whole, as before.
        """
        state = inspect(row)
        if not state.persistent or state.modified:
            return None
        if (row.dedupe_key, row.status, row.title, row.company, row.posted_at, row.first_seen, row.snoozed_until) != (
            job.dedupe_key,
            job.status,
            job.title,
            job.company,
            job.posted_at,
            job.first_seen,
            job.snoozed_until,
        ):
            return None
        stored = row.data or {}
        if any(k in stored and k not in data for k in BOOKKEEPING):
            return None
        if {k: v for k, v in data.items() if k not in BOOKKEEPING} != {k: v for k, v in stored.items() if k not in BOOKKEEPING}:
            return None
        return {k: data[k] for k in BOOKKEEPING if k in data and data[k] != stored.get(k)}

    def _touch_jobs(self, touched: Iterable[tuple[JobRow, dict[str, Any]]]) -> None:
        """Write the bookkeeping fields of rows nothing else changed on, in place (3 Dec).

        One UPDATE per distinct set of values (a run's `lastSeen` is one value, so one or two in
        all), merged into the stored JSON by the database — `jsonb ||` on Postgres, `json_patch` on
        SQLite — so the jobs' text is never sent back. The rows in memory already read this way
        (`upsert_jobs`), so the session is not asked to synchronise.
        """
        groups: dict[tuple[tuple[str, Any], ...], list[str]] = {}
        for row, patch in touched:
            groups.setdefault(tuple(sorted(patch.items())), []).append(row.id)
        postgres = self.s.get_bind().dialect.name == "postgresql"
        for items, ids in groups.items():
            patch = bindparam("bookkeeping", dict(items), type_=Json)
            merged = JobRow.data.op("||")(patch) if postgres else func.json_patch(JobRow.data, patch)
            for chunk in _chunks(ids):
                self.s.execute(
                    update(JobRow)
                    .where(JobRow.user_id == self.account, JobRow.id.in_(chunk))
                    .values(data=merged)
                    .execution_options(synchronize_session=False)
                )

    def _copy_of(
        self,
        job: Job,
        by_company: dict[str, tuple[list[str], list[str]]],
        row_for: Callable[[str], JobRow | None] | None = None,
        *,
        prefetch: Callable[[list[str]], None] | None = None,
        job_for: Callable[[JobRow], Job] | None = None,
    ) -> JobRow | None:
        """A saved job this one is a copy of, from another site (NORM-06).

        The title test runs first, on the index alone: an employer board's 571 jobs are checked
        against every new job from that employer, and building each as a `Job` to find the titles
        differ was the slow part.
        """
        ids, titles = by_company.get(dedupe.employer_key(job.company, job.title), ([], []))
        # 20 Dec (Phase 2): the title test in one call over the employer's titles (`dedupe.copy_candidates`).
        candidates = [
            ids[at] for at in dedupe.copy_candidates(dedupe.normalise_title(dedupe.bare_title(job.company, job.title)), titles)
        ]
        if prefetch is not None:
            prefetch(candidates)
        for job_id in candidates:
            row = row_for(job_id) if row_for is not None else owned(self.s, JobRow, job_id)
            if row is not None and dedupe.is_copy_elsewhere(job_for(row) if job_for is not None else self._job(row), job):
                logfire.info(
                    "{title} at {company} is a copy of a saved job, from another site; merged",
                    title=job.title,
                    company=job.company,
                    saved=row.id,
                    link=job.apply_url,
                )
                return row
        return None

    def inbox_last_uid(self) -> int | None:
        """MAIL-09: the highest UID already processed."""
        value = get_kv(self.s, "inboxLastUid")
        return int(value) if isinstance(value, int | float) else None

    def set_inbox_last_uid(self, uid: int) -> None:
        set_kv(self.s, "inboxLastUid", int(uid))
        self.s.flush()

    def ats_discovered_at(self) -> str | None:
        """ATS-05: when WERA last searched for new boards. None means never."""
        value = get_kv(self.s, "atsDiscoveredAt")
        return value if isinstance(value, str) else None

    def set_ats_discovered_at(self, at: str) -> None:
        """Written whether or not the search found anything, so a provider outage doesn't make
        WERA retry every single run and spend the credits it was trying to save."""
        set_kv(self.s, "atsDiscoveredAt", at)
        self.s.flush()

    def credits_this_week(self) -> int:
        """Firecrawl credits spent by runs started in the last seven days (`max_credits_per_week`)."""
        since = iso(self.now - 7 * DAY)
        total = self.s.scalar(select(func.sum(IntakeRunRow.credits_used)).where(IntakeRunRow.started_at >= since))
        return int(total or 0)

    def sites_discovered_at(self) -> str | None:
        """SRCH-12: when WERA last looked for new boards. None means never."""
        value = get_kv(self.s, "sitesDiscoveredAt")
        return value if isinstance(value, str) else None

    def set_sites_discovered_at(self, at: str) -> None:
        """Written whether or not anything was found, like `set_ats_discovered_at`: a provider
        outage must not make every later run retry and spend the credits it was saving."""
        set_kv(self.s, "sitesDiscoveredAt", at)
        self.s.flush()

    def review_site(self, domain: str, *, approve: bool) -> list[SiteOption]:
        """SRCH-04: record a person's decision about a board WERA proposed.

        Approving does **two** things, and forgetting the second is the difference between a
        working feature and one that visibly does nothing: it sets `terms_reviewed_on`, *and* it
        adds the domain to the search profile. `usable_sites` requires both — a reviewed board
        the profile doesn't list is still never searched.

        Never creates an entry. A route that could invent a site would be a route that could be
        talked into searching anything.
        """
        from datetime import date

        from ..config import sites_file, write_sites

        file = sites_file()
        found = next((s for s in file.sites if s.domain == domain), None)
        if found is None:
            raise ApiError(404, "NOT_FOUND", f"WERA doesn't know a board called {domain}.")
        if is_linkedin_url(f"https://{domain}") or domain == "linkedin.com":
            raise ApiError(422, "LINKEDIN_BLOCKED", "WERA never searches LinkedIn.")
        if found.terms_reviewed_on or found.declined_on:
            raise ApiError(409, "INVALID_STATE", f"{domain} has already been decided on.")

        today = date.fromisoformat(iso(self.now)[:10])
        updated = found.model_copy(update={"terms_reviewed_on": today} if approve else {"declined_on": today})
        write_sites(file.model_copy(update={"sites": [updated if s.domain == domain else s for s in file.sites]}))

        profile = self.get_profile()
        enabled = [d for d in profile.sites if d != domain]
        if approve:
            enabled.append(domain)
        self.put_profile(profile.model_copy(update={"sites": enabled}))
        return self.sites()

    def rechecked_at(self) -> str | None:
        """SRCH-13: when the lifecycle sweep last ran. None means never."""
        value = get_kv(self.s, "recheckedAt")
        return value if isinstance(value, str) else None

    def set_recheck(self, summary: dict[str, Any]) -> None:
        """Records the sweep and its figures, whether or not it found anything.

        Written unconditionally, for the same reason `set_ats_discovered_at` is: a sweep that
        answered nothing must not make the next request retry it immediately. The figures ride
        along so the Jobs screen can say what left and why, instead of jobs quietly vanishing.
        """
        set_kv(self.s, "recheckedAt", iso(self.now))
        set_kv(self.s, "recheck", {"at": iso(self.now), **summary})
        self.s.flush()

    def last_recheck(self) -> dict[str, Any]:
        value = get_kv(self.s, "recheck")
        return value if isinstance(value, dict) else {}

    def job_questions(self, job_id: str) -> list[str]:
        return list(self._job_row(job_id).questions)

    def set_job_questions(self, job_id: str, questions: list[str]) -> None:
        self._job_row(job_id).questions = questions
        self.s.flush()

    def application_job_id(self, app_id: str) -> str:
        """Which job an application belongs to — the graph's threads are keyed by job."""
        return self._app_row(app_id).job_id

    def drafting_applications(self) -> list[tuple[str, str]]:
        """`(job_id, application_id)` for every application mid-draft (REL-03)."""
        rows = self.s.execute(select(ApplicationRow.job_id, ApplicationRow.id).where(ApplicationRow.status == "drafting")).all()
        return [(job_id, app_id) for job_id, app_id in rows]

    def drafting_job_ids(self) -> list[str]:
        """Jobs whose application is mid-draft — the candidates for restart recovery (REL-03)."""
        return list(self.s.scalars(select(ApplicationRow.job_id).where(ApplicationRow.status == "drafting")).all())

    def _load_pack(self, app_id: str) -> Pack | None:
        """The pack, or None when there isn't a showable one yet.

        A half-written pack is an expected state, not corruption: the graph writes one document
        per step, and a draft that fails partway is parked as `changes_requested` with the
        reason (see `fail_draft`) while keeping what it managed to build. A dev-server restart
        mid-draft leaves the same thing behind.

        `answers` is the one kind that is genuinely optional — a job with no application
        questions has none to draft — so its absence is an empty list rather than a missing
        pack. The other three are what a pack *is*; without any one of them there is nothing to
        show, and the screen says the draft didn't finish instead of answering 500 for every
        application on it.
        """
        rows = self.s.scalars(select(DocumentRow).where(DocumentRow.application_id == app_id).order_by(DocumentRow.version)).all()
        latest = {r.kind: r.content for r in rows}
        if not all(kind in latest for kind in ("cv", "letter", "ats")):
            return None
        return Pack(
            cv=TailoredCV.model_validate(latest["cv"]),
            letter=CoverLetter.model_validate(latest["letter"]),
            ats=AtsReport.model_validate(latest["ats"]),
            answers=[AnswerItem.model_validate(a) for a in latest.get("answers", {}).get("items", [])],
            analysis=JobAnalysis.model_validate(latest["analysis"]) if "analysis" in latest else None,
            cv_file=CvFileState.model_validate(latest["rendercv"]) if "rendercv" in latest else None,
            company=CompanyBrief.model_validate(latest["company"]) if "company" in latest else None,
            optimise=OptimiseReport.model_validate(latest["optimise"]) if "optimise" in latest else None,
        )

    def _save_pack(self, app_id: str, pack: Pack, kinds: tuple[str, ...] = PACK_KINDS) -> None:
        """Each save is a new version of the changed documents (G2-02); old versions stay."""
        content = {
            "cv": pack.cv.model_dump(mode="json"),
            "letter": pack.letter.model_dump(mode="json"),
            "ats": pack.ats.model_dump(mode="json"),
            "answers": {"items": [a.model_dump(mode="json") for a in pack.answers]},
        }
        for kind in kinds:
            self._save_document(app_id, kind, content[kind])

    def _app_row(self, app_id: str) -> ApplicationRow:
        row = self.s.get(ApplicationRow, app_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND", "That application doesn't exist.")
        return row

    def _draft(self, app: ApplicationRow) -> DraftProgress | None:
        """Which document the graph is on, and how far through the pack that is (PERF-03)."""
        if app.status != "drafting":
            return None
        step = app.draft_step if app.draft_step in DRAFT_ORDER else DRAFT_ORDER[0]
        return DraftProgress(step=step, progress=(DRAFT_ORDER.index(step) + 1) / (len(DRAFT_ORDER) + 1))

    def _with_job(
        self, app: ApplicationRow, include_pack: bool, pack: Pack | None = None, marks: dict[str, Any] | None = None
    ) -> ApplicationWithJob:
        job = self._job(self._job_row(app.job_id))
        fit = self.scored(job).fit
        from_summary = self._from_summary(app, job, marks)
        if include_pack and app.status != "drafting" and pack is None:
            pack = self._load_pack(app.id)
        base = Application(
            id=app.id,
            job_id=app.job_id,
            status=app.status,
            created_at=app.created_at,
            draft_started_at=app.draft_started_at,
            change_note=app.change_note,
            pack=pack if include_pack and app.status != "drafting" else None,
            approved_at=app.approved_at,
            submitted_at=app.submitted_at,
            follow_up_at=app.follow_up_at,
            interview_at=app.interview_at,
            notes=app.notes,
        )
        return ApplicationWithJob(
            **base.model_dump(),
            job=ApplicationJob(
                id=job.id,
                title=job.title,
                company=job.company,
                location=job.location,
                remote=job.remote,
                apply_url=job.apply_url,
                linkedin_url=job.linkedin_url,
                careers_url=careers_url(job.ats),
                fit_total=fit.total,
            ),
            draft=self._draft(app),
            from_summary=from_summary,
            summary_chars=len(job.description_md or "") if from_summary else None,
        )

    def list_applications(self) -> list[ApplicationListItem]:
        """Every application with its job and ATS coverage, in a fixed number of queries.

        4 Dec: it was six round trips per application — the job and its fit report each read
        twice, the documents, the from-summary mark — 114 for 18 applications, about 6 s against
        Supabase, while the Review screen polls it every 2 s during a draft. The session's identity
        map holds rows weakly, so a row read and dropped was read again; the rows are now loaded
        together and held (`held`) while the list is built, and `session.get` finds them. A mark
        that isn't there can't be held, so the marks read are passed down (`marks`)."""
        self.settle()
        rows = sorted(self.s.scalars(select(ApplicationRow)).all(), key=lambda a: a.created_at, reverse=True)
        job_ids = {app.job_id for app in rows}
        held = [
            *self.s.scalars(select(JobRow).where(JobRow.id.in_(job_ids))),
            *self.s.scalars(select(FitReportRow).where(FitReportRow.job_id.in_(job_ids))),
        ]
        keys = [f"{FROM_SUMMARY_KEY}{app.id}" for app in rows]
        mine = select(KvRow).where(KvRow.user_id == account_of(self.s), KvRow.key.in_(keys))  # `kv` isn't scoped for us
        marks = {row.key: row.value for row in self.s.scalars(mine)}
        coverage = self._list_coverage([app.id for app in rows if app.status != "drafting"])
        out = []
        for app in rows:
            item = self._with_job(app, False, marks=marks)
            ats = coverage.get(app.id)
            out.append(
                ApplicationListItem(
                    **item.model_dump(),
                    coverage=ats.coverage if ats else None,
                    coverage_unmeasured=_unmeasured(ats) if ats else None,
                )
            )
        del held
        return out

    def _list_coverage(self, app_ids: list[str]) -> dict[str, AtsReport]:
        """The current ATS report of each application with a showable pack (`_load_pack`'s rule:
        a CV, a letter and an ATS report), in two queries: which kinds each has, then the ATS
        reports' content alone — not every version of every document."""
        if not app_ids:
            return {}
        kinds: dict[str, set[str]] = {}
        for app_id, kind in self.s.execute(
            select(DocumentRow.application_id, DocumentRow.kind)
            .where(DocumentRow.application_id.in_(app_ids), DocumentRow.kind.in_(("cv", "letter")))
            .distinct()
        ):
            kinds.setdefault(app_id, set()).add(kind)
        latest: dict[str, dict[str, Any]] = {}
        for app_id, content in self.s.execute(
            select(DocumentRow.application_id, DocumentRow.content)
            .where(DocumentRow.application_id.in_(app_ids), DocumentRow.kind == "ats")
            .order_by(DocumentRow.version)
        ):
            latest[app_id] = content
        return {
            app_id: AtsReport.model_validate(content)
            for app_id, content in latest.items()
            if kinds.get(app_id, set()) >= {"cv", "letter"}
        }

    def get_application(self, app_id: str) -> ApplicationWithJob:
        self.settle()
        return self._with_job(self._app_row(app_id), True)

    def regenerate(self, app_id: str, note: str) -> ApplicationWithJob:
        self.settle()
        app = self._app_row(app_id)
        if app.status not in ("ready_for_review", "changes_requested"):
            raise ApiError(409, "INVALID_STATE", "Only a pack waiting for review can be regenerated.")
        self._assert_budget()
        # Back to drafting. The graph redrafts from Gate 2 with the note as hints; the previous
        # versions of each document stay, so nothing the person saw is lost (G2-02).
        stored = self._cv_file_row(app.id)
        if stored and stored.get("editedByUser"):
            # The redraft writes a new tailored CV, and a file still holding the old rewrite would
            # quietly keep it out of the PDF. The design stays; the dialog said the rewrite goes.
            self._save_document(app.id, "rendercv", {**stored, "editedByUser": False})
        app.status = "drafting"
        app.change_note = note.strip() or None
        app.draft_started_at = iso(self.now)
        app.draft_step = DRAFT_ORDER[0]
        self._mark_drafted_from(app.id, self._job(self._job_row(app.job_id)))
        self.s.add(DecisionRow(job_id=app.job_id, gate=2, decision="request_changes", note=note, decided_at=iso(self.now)))
        self.s.flush()
        return self._with_job(app, True)

    def approve_pack(self, app_id: str) -> ApplicationWithJob:
        self.settle()
        app = self._app_row(app_id)
        if app.status != "ready_for_review":
            raise ApiError(409, "INVALID_STATE", "Only a pack waiting for review can be approved.")
        app.status = "approved"
        app.approved_at = iso(self.now)
        self.s.add(DecisionRow(job_id=app.job_id, gate=2, decision="approve", decided_at=app.approved_at))
        self.s.flush()
        logfire.info("Gate 2 approved {app_id}", app_id=app_id, job_id=app.job_id)
        GATE2_APPROVALS.add(1)
        return self._with_job(app, True)

    def patch_application(self, app_id: str, patch: ApplicationPatchIn) -> ApplicationWithJob:
        self.settle()
        app = self._app_row(app_id)
        if patch.status and patch.status != app.status:
            if patch.status not in ALLOWED[app.status]:
                raise ApiError(
                    409, "INVALID_TRANSITION", f"An application can't move from {_human(app.status)} to {_human(patch.status)}."
                )
            job = self._job(self._job_row(app.job_id))
            if patch.status == "discarded":
                # Cancelling a draft puts the job back on the shortlist; discarding a finished pack
                # rejects it. Either is a decision (MATCH-11, 19 Nov): a discard is a Gate 2 "no" to
                # the job, learned from like a Gate 1 reject; a cancelled draft says nothing about it.
                before = self.scored_or_none(job)
                features = learning.features_of(job, before)
                cancelled = app.status == "drafting"
                job.status = "new" if cancelled else "rejected"
                save_job(self.s, job)
                self._record_decision(
                    job.id,
                    2,
                    "cancel" if cancelled else "discard",
                    features,
                    before,
                    reason_code=patch.reason_code,
                    reason=patch.reason,
                    coded=not cancelled,
                )
                logfire.info("Gate 2 {decision} on {app_id}", decision="cancel" if cancelled else "discard", app_id=app_id)
            if patch.status == "submitted":
                # TRK-02 (23 Nov): the day the person says they applied, else now; the follow-up
                # defaults to a week after it, so a card marked late can be due already.
                applied = _applied_ms(patch.submitted_at, self.now) if patch.submitted_at else self.now
                app.submitted_at = iso(applied)
                app.follow_up_at = app.follow_up_at or iso(applied + 7 * DAY)
                # 15 Dec (M46): days from the pack's start to the person saying they applied.
                started = parse_ms(app.created_at) if app.created_at else applied
                capture("applied", {"days_to_apply": max(0, round((applied - started) / DAY, 1))}, session=self.s)
            app.status = patch.status
        elif patch.submitted_at:
            # A correction to the applied date, on an application that has one.
            if not app.submitted_at:
                raise ApiError(409, "INVALID_STATE", "Only an application you've submitted has an applied date.")
            app.submitted_at = iso(_applied_ms(patch.submitted_at, self.now))
        if patch.notes is not None:
            app.notes = patch.notes
        if "follow_up_at" in patch.model_fields_set:
            app.follow_up_at = _normal_iso(patch.follow_up_at)
        if "interview_at" in patch.model_fields_set:
            app.interview_at = _normal_iso(patch.interview_at)
        self.s.flush()
        return self._with_job(app, False)

    def edit_document(self, doc_id: str, patch: DocumentPatchIn) -> ApplicationWithJob:
        """G2-02 in-place edits, TAIL-06 add-back. Edits are marked and are not re-guarded."""
        self.settle()
        app_id, kind = _split_doc_id(doc_id)
        app = self._app_row(app_id)
        pack = self._load_pack(app.id) if app.status == "ready_for_review" else None
        if pack is None:
            raise ApiError(409, "INVALID_STATE", "Only a pack waiting for review can be edited.")
        job = self._job(self._job_row(app.job_id))
        text = patch.text.strip() if patch.text is not None else None
        changed: tuple[str, ...]

        if kind == "cv":
            if pack.cv_file and pack.cv_file.edited_by_user:
                raise ApiError(
                    409,
                    "CV_FILE_EDITED",
                    "You've rewritten this CV in the file editor, and the PDF uses your version. "
                    "Discard those edits there to change lines here.",
                )
            doc = pack.cv
            if patch.target == "summary":
                if not text:
                    raise ApiError(422, "VALIDATION", "The summary can't be empty.")
                doc.summary = Cited(text=text, source_ids=doc.summary.source_ids, edited_by_user=True)
            elif patch.target in ("add", "remove"):
                if not patch.bullet_id:
                    raise ApiError(422, "VALIDATION", "Which line?")
                if patch.target == "add":
                    self._add_bullet(doc, patch.bullet_id)
                else:
                    _remove_bullet(doc, patch.bullet_id)
                doc.guard = guard_cv(doc, self.cv(), self._evidence(job.id))
            else:
                m = re.fullmatch(r"s(\d+)\.i(\d+)\.b(\d+)", patch.target)
                bullet = None
                if m:
                    si, ii, bi = (int(g) for g in m.groups())
                    try:
                        bullet = doc.sections[si].items[ii].bullets[bi]
                    except IndexError:
                        bullet = None
                if bullet is None:
                    raise ApiError(404, "NOT_FOUND", "That line no longer exists.")
                if not text:
                    raise ApiError(422, "VALIDATION", "A line can't be empty. Remove it instead.")
                bullet.text = text
                bullet.edited_by_user = True
            pack.ats = self._measure_ats(app, pack, job)
            changed = ("cv", "ats")
        elif kind == "letter":
            m = re.fullmatch(r"p(\d+)", patch.target)
            idx = int(m.group(1)) if m else -1
            if not (0 <= idx < len(pack.letter.paragraphs)):
                raise ApiError(404, "NOT_FOUND", "That paragraph no longer exists.")
            if not text:
                raise ApiError(422, "VALIDATION", "A paragraph can't be empty.")
            para = pack.letter.paragraphs[idx]
            para.text = text
            para.edited_by_user = True
            pack.letter.word_count = sum(len([w for w in re.split(r"\s+", p.text) if w]) for p in pack.letter.paragraphs)
            # The ATS report measures the letter too now, so an edit that adds or removes a
            # keyword has to show up there — the same reason a CV edit refreshes it.
            pack.ats = self._measure_ats(app, pack, job)
            changed = ("letter", "ats")
        elif kind == "answers":
            answer = next((a for a in pack.answers if a.id == patch.target), None)
            if answer is None:
                raise ApiError(404, "NOT_FOUND", "That question no longer exists.")
            answer.answer = text or None
            changed = ("answers",)
        else:
            raise ApiError(404, "NOT_FOUND", "Unknown document.")
        self._save_pack(app.id, pack, changed)
        return self._with_job(app, True, pack)

    # ---- the CV file (EXP-01, 18 Nov): RenderCV ----

    def _cv_file_row(self, app_id: str) -> dict[str, Any] | None:
        row = self.s.scalar(
            select(DocumentRow)
            .where(DocumentRow.application_id == app_id, DocumentRow.kind == "rendercv")
            .order_by(DocumentRow.version.desc())
            .limit(1)
        )
        return row.content if row else None

    def _cv_document(self, app: ApplicationRow, pack: Pack, job: Job) -> tuple[dict[str, Any], str | None, list[str]]:
        """The CV file as it stands: the document, the person's own text if they rewrote it, and
        any roles it had to leave out.

        Until they rewrite the `cv:` part it is rebuilt from the tailored CV on every read, with
        their design, so a line edited on the review screen is in the PDF without a second step.
        """
        from ..export import cv_yaml

        stored = self._cv_file_row(app.id)
        if stored and stored.get("editedByUser"):
            return cv_yaml.parse(stored["yaml"]), stored["yaml"], []
        design = locale = None
        if stored:
            try:
                prior = cv_yaml.parse(stored["yaml"])
                design, locale = prior.get("design"), prior.get("locale")
            except cv_yaml.CvFileInvalid:
                logfire.warn("Stored CV file for {app_id} no longer parses; using the default design", app_id=app.id)
        document, unresolved = cv_yaml.build(
            pack.cv, self.cv(), design=design or cv_yaml.default_design(size=cv_yaml.page_size(job)), locale=locale
        )
        return document, None, unresolved

    def _cv_dated(self, app: ApplicationRow) -> datetime:
        """The date a CV is rendered as: approval, so an approved pack's bytes never change (EXP-03)."""
        return datetime.fromisoformat(app.approved_at or app.created_at)

    def _reviewable(self, app_id: str) -> tuple[ApplicationRow, Pack, Job]:
        app = self._app_row(app_id)
        pack = self._load_pack(app.id) if app.status != "drafting" else None
        if pack is None:
            raise ApiError(409, "NO_PACK", "This application has no drafted pack yet.")
        return app, pack, self._job(self._job_row(app.job_id))

    def _measure_ats(self, app: ApplicationRow, pack: Pack, job: Job) -> AtsReport:
        """The ATS report for the CV that will be sent: the file's text, and the page count of the
        PDF it renders to. A rewritten file is read back as a tailored CV for the parts that
        need structure (which line is in the latest role); the pack's own draft isn't changed."""
        from ..export import cv_pdf, cv_yaml
        from ..nodes.ats import build_ats

        cv = self.cv()
        document, own, _ = self._cv_document(app, pack, job)
        pages: int | None = None
        try:
            pages = cv_pdf.page_count(cv_pdf.render(document, self.get_contact(), on=self._cv_dated(app)))
        except Exception as err:  # the editor and the lint both say why; the estimate stands in
            logfire.warn("CV file for {app_id} didn't render for the ATS check: {err}", app_id=app.id, err=str(err))
        return build_ats(
            cv_yaml.as_tailored(document, pack.cv, cv) if own is not None else pack.cv,
            cv=cv,
            evidence=self._evidence(job.id),
            cv_pages=self._settings()["cvPages"],
            job=job,
            letter=pack.letter,
            text=cv_yaml.text(document),
            pages=pages,
        )

    def remeasure_ats(self, *, apply: bool = False) -> list[tuple[str, str, float, float]]:
        """Every drafted pack's ATS report measured again with today's matcher (20 Nov).

        A report is a measurement taken when the pack was drafted or last edited, so a matcher that
        learns new spellings (UPSK-01: "Financial Modeling" for "financial modelling", DCF for
        discounted cash flow) leaves older reports counting fewer keywords than the Job vs CV tab
        shows. No model call: the CV, letter and job are as they were. Returns (application, company,
        old score, new score) for each report whose score moves.
        """
        moved: list[tuple[str, str, float, float]] = []
        rows = self.s.scalars(select(ApplicationRow).where(ApplicationRow.status.notin_(("drafting", "discarded")))).all()
        for app in rows:
            pack = self._load_pack(app.id)
            if pack is None or pack.ats is None:
                continue
            job = self._job(self._job_row(app.job_id))
            fresh = self._measure_ats(app, pack, job)
            if fresh.score != pack.ats.score or fresh.coverage != pack.ats.coverage:
                moved.append((app.id, job.company, pack.ats.score, fresh.score))
                if apply:
                    pack.ats = fresh
                    self._save_pack(app.id, pack, ("ats",))
        self.s.flush()
        return moved

    def recheck_ats(self, app_id: str) -> AtsReport:
        """3 Dec: a pack's ATS report measured again against the master CV as it is now.

        A report answers `in_master_cv` for the CV it was measured against, and nothing measured
        it again when the CV changed: the law CV's packs drafted on 25 Nov, before its import on
        29 Nov, still said 0 of 19 keywords backed. This is `_measure_ats` on the pack as stored —
        its tailored CV (or the person's file), its letter, the job's stored keywords — so no model
        is called, and the result is a new version of the `ats` document. The CV and letter don't
        change: a pack drafted for another CV is redrafted by "Request changes", not by this.
        """
        self.settle()
        app, pack, job = self._reviewable(app_id)
        pack.ats = self._measure_ats(app, pack, job)
        self._save_pack(app.id, pack, ("ats",))
        logfire.info(
            "ATS re-checked for {app_id} against CV v{cv_version}: coverage {coverage}",
            app_id=app.id,
            cv_version=pack.ats.cv_version,
            coverage=pack.ats.coverage,
            drafted_for=pack.cv.cv_version,
        )
        return pack.ats

    def ats_view(self, app_id: str) -> tuple[Pack, Job, TailoredCV, str]:
        """(20 Nov) A pack as `_measure_ats` reads it, for the side-by-side view and the Writing
        card (ATSC-08/09): the pack, its job, the CV as a tailored CV (the person's rewritten
        file read back as one, if they rewrote it), and the text the CV file prints. Read only."""
        from ..export import cv_yaml

        app, pack, job = self._reviewable(app_id)
        document, own, _ = self._cv_document(app, pack, job)
        doc = cv_yaml.as_tailored(document, pack.cv, self.cv()) if own is not None else pack.cv
        return pack, job, doc, cv_yaml.text(document)

    def cv_file(self, app_id: str) -> CvFile:
        from ..export import cv_yaml

        self.settle()
        app, pack, job = self._reviewable(app_id)
        document, own, unresolved = self._cv_document(app, pack, job)
        design = document.get("design") or {}
        size = (design.get("page") or {}).get("size") or cv_yaml.page_size(job)
        name, location, links = cv_yaml.header(document)
        return CvFile(
            yaml=own if own is not None else cv_yaml.dump(document),
            theme=design.get("theme") or cv_yaml.DEFAULT_THEME,
            page_size="us-letter" if size == "us-letter" else "a4",
            edited_by_user=own is not None,
            editable=app.status == "ready_for_review",
            themes=cv_yaml.themes("us-letter" if size == "us-letter" else "a4"),
            name=name,
            location=location,
            links=links,
            blocks=cv_yaml.blocks(document),
            unresolved_role_ids=unresolved,
        )

    def save_cv_file(self, app_id: str, body: CvFileIn) -> tuple[CvFile, ApplicationWithJob]:
        """The person's file, or WERA's again (`reset`). Their wording is theirs, as with any edit
        (G2-02): it isn't re-guarded, and it is marked as theirs."""
        from ..export import cv_pdf, cv_yaml

        self.settle()
        app, pack, job = self._reviewable(app_id)
        if app.status != "ready_for_review":
            raise ApiError(409, "INVALID_STATE", "Only a pack waiting for review can be edited.")
        current, _, _ = self._cv_document(app, pack, job)
        if body.reset:
            document, _ = cv_yaml.build(pack.cv, self.cv(), design=current.get("design"), locale=current.get("locale"))
            text, edited = cv_yaml.dump(document), False
        else:
            if body.yaml is None:
                raise ApiError(422, "VALIDATION", "Send the file, or reset it.")
            try:
                document = cv_yaml.load(body.yaml)
                # RenderCV can accept a file Typst then can't set (a hand-written `#call`), so
                # nothing is saved that wouldn't download.
                cv_pdf.render(document, self.get_contact(), on=self._cv_dated(app))
            except cv_yaml.CvFileInvalid as err:
                raise _cv_file_error(err.issues) from err
            except Exception as err:
                raise _cv_file_error(
                    [CvIssue(message=f"RenderCV accepted the file but couldn't typeset it: {_first_line(err)}")]
                ) from err
            derived, _ = cv_yaml.build(pack.cv, self.cv(), design=document.get("design"), locale=document.get("locale"))
            text, edited = body.yaml, cv_yaml.content(document) != cv_yaml.content(derived)
        theme = (document.get("design") or {}).get("theme") or cv_yaml.DEFAULT_THEME
        self._save_document(app.id, "rendercv", {"yaml": text, "theme": theme, "editedByUser": edited})
        pack.cv_file = CvFileState(theme=theme, edited_by_user=edited)
        pack.ats = self._measure_ats(app, pack, job)
        self._save_pack(app.id, pack, ("ats",))
        return self.cv_file(app_id), self._with_job(app, True, pack)

    def preview_cv_file(self, app_id: str, body: CvFileIn) -> CvPreview:
        """The file as page images, saved or not. Problems come back as issues, not errors: the
        editor asks while the person types, and a half-written line is not a failure."""
        from ..export import cv_pdf, cv_yaml

        app, pack, job = self._reviewable(app_id)
        try:
            document = (
                cv_yaml.load(body.yaml) if body.yaml is not None and not body.reset else self._cv_document(app, pack, job)[0]
            )
            return CvPreview(pages=cv_pdf.preview(document, self.get_contact(), on=self._cv_dated(app)), issues=[])
        except cv_yaml.CvFileInvalid as err:
            return CvPreview(pages=[], issues=err.issues)
        except Exception as err:
            return CvPreview(pages=[], issues=[CvIssue(message=f"RenderCV couldn't typeset it: {_first_line(err)}")])

    # ---- the company brief (18 Nov) ----

    def company_brief(self, app_id: str) -> ApplicationWithJob:
        """What the post and the company's own About page say about it, each item quoted and
        checked (`llm_outputs.CompanyBriefOutput`). One page, one fast-tier call. A brief without
        a site page says why there isn't one, and is written from the post alone."""
        from ..nodes.fit import _job_block
        from ..schemas.llm_outputs import CompanyBriefOutput
        from ..schemas.pack import BriefItem, CompanySource
        from ..sources import company_page

        self.settle()
        app, pack, job = self._reviewable(app_id)
        self._assert_budget()
        page, note = company_page.read(job)
        site = untrusted(f"page from {page.url}", page.text) if page else f"No page from the company's own site. {note}"
        out = structured(
            self.s,
            "company.brief",
            CompanyBriefOutput,
            {"job": _job_block(job), "site": site},
            context={"post": job.description_md or "", "site": page.text if page else "", "company": job.company},
        )
        brief = CompanyBrief(
            company=job.company,
            items=[BriefItem.model_validate(i.model_dump()) for i in out.items],
            site=CompanySource(url=page.url, fetched_at=iso(self.now), text_hash=page.text_hash, text=page.text)
            if page
            else None,
            site_note=note,
            model=self._settings()["models"]["fast"],
            created_at=iso(self.now),
        )
        self._save_document(app.id, "company", brief.model_dump(mode="json"))
        pack.company = brief
        return self._with_job(app, True, pack)

    def rewrite_letter(self, app_id: str) -> ApplicationWithJob:
        """Redraft the letter alone, with the company brief (18 Nov). The CV, its file and the
        answers are kept; the letter goes back to drafting and the review screen waits on it."""
        from . import drafting

        self.settle()
        app = self._app_row(app_id)
        if app.status != "ready_for_review" or self._load_pack(app.id) is None:
            raise ApiError(409, "INVALID_STATE", "Only a pack waiting for review can have its letter rewritten.")
        self._assert_budget()
        app.status, app.draft_step, app.change_note = "drafting", "letter", "Rewriting the letter with the company brief"
        app.draft_started_at = iso(self.now)
        self.s.add(
            DecisionRow(
                job_id=app.job_id,
                gate=2,
                decision="request_changes",
                note="letter only, with the company brief",
                decided_at=iso(self.now),
            )
        )
        self.s.flush()
        self.defer(lambda: drafting.redraft_letter(app_id), name=f"letter:{app_id}")
        return self._with_job(app, True)

    def cv_pdf(self, app_id: str) -> bytes:
        """The CV as PDF, with the contact details in it. The web route holds the approval gate
        (G2-03), as it does for every other download, and lints the file before handing it over."""
        from ..export import cv_pdf, cv_yaml

        app, pack, job = self._reviewable(app_id)
        document, _, _ = self._cv_document(app, pack, job)
        try:
            out = cv_pdf.render(document, self.get_contact(), on=self._cv_dated(app))
        except cv_yaml.CvFileInvalid as err:
            raise _cv_file_error(err.issues) from err
        assert isinstance(out, bytes)
        return out

    def _add_bullet(self, doc: TailoredCV, bullet_id: str) -> None:
        cv = self.cv()
        roles = [*cv.experience, *cv.projects]
        role = next((r for r in roles if any(b.id == bullet_id for b in r.bullets)), None)
        if role is None:
            raise ApiError(404, "NOT_FOUND", "That line isn't in your master CV any more.")
        bullet = next(b for b in role.bullets if b.id == bullet_id)
        kind = "experience" if role in cv.experience else "projects"
        section = next((s for s in doc.sections if s.kind == kind), None)
        if section is None:
            section = CvSection(kind=kind, items=[])
            if kind == "experience":
                doc.sections.insert(0, section)
            else:
                doc.sections.append(section)
        item = next((i for i in section.items if i.role_id == role.id), None)
        if item is None:
            item = CvItem(role_id=role.id, bullets=[])
            order = [r.id for r in (cv.experience if kind == "experience" else cv.projects)]
            section.items.append(item)
            section.items.sort(key=lambda i: order.index(i.role_id))
        item.bullets.append(Cited(text=bullet.text, source_ids=[bullet.id]))
        ids = [b.id for b in role.bullets]
        # `source_ids` is allowed to be empty by the contract — the guard normally drops an
        # uncited line, but a user-edited one is exempt (G2-02) — so this sorts on "the first
        # source if there is one" rather than indexing and hoping.
        item.bullets.sort(key=lambda b: ids.index(b.source_ids[0]) if b.source_ids and b.source_ids[0] in ids else -1)
        doc.omitted_bullet_ids = [i for i in doc.omitted_bullet_ids if i != bullet_id]

    # ---- Intake runs (SRCH-06…08, PRF-05, UX-01) ----

    def estimate(self, channels: list[str]) -> Estimate:
        """PRF-05: what a search will cost, before it runs.

        `queries` are Serper searches — tier 1 of the plan, which a search always sends; later
        tiers only go when it is short of 8 jobs, and are capped at `max_serper_queries` either way.
        `credits` are Firecrawl's: the pessimistic case of a few postings no free rung can read,
        priced at the rate the cap counts in (COST-05), so the dialog and the cap can't disagree.
        """
        from ..sources.firecrawl_search import JSON_SCRAPE_CREDITS

        board = "board_search" in channels
        queries = 0
        if board:
            planned, _matrix = self.search_queries(refresh=False)
            queries = min(sum(1 for q in planned if q.tier == 1), wera().max_serper_queries)
        # Paid reads are the exception: a run reads most postings from their own markup or with the
        # fast model. Revise from a real run's `fallbackPages`, which is recorded for this.
        pages = 3 if board else 0
        stats = channel_stats(self.s)
        return Estimate(
            queries=queries,
            pages=pages,
            credits=pages * JSON_SCRAPE_CREDITS,
            usd=0.02,
            companies=stats["watchlist"]["companies"] if "watchlist" in channels else 0,
            demo=get_settings().wera_demo_mode,
        )

    def start_runs(self, channels: list[str], *, scheduled: bool = False) -> dict[str, str]:
        """Creates one `intake_runs` row per channel and returns channel → run id (SRCH-08).

        A scheduled run doesn't refuse when the budget is spent the way a person's click does;
        it records the refusal on its own row instead, so tomorrow's run still happens.
        """
        return self._start_runs(channels, scheduled=scheduled)

    def start_runs_for_api(self, channels: list[str]) -> RunIds:
        """What the route returns: just the ids."""
        return RunIds(run_ids=list(self._start_runs(channels, scheduled=False).values()))

    def _search_refusal(self) -> ApiError | None:
        from .plans import search_refusal

        return search_refusal(self.s, self.now)

    def enabled_channels(self, channels: list[str]) -> list[str]:
        """Those of `channels` the search profile has on. 15 Dec (M44): asked by the scheduler before it
        starts a run, so an account with its inbox off is skipped instead of refused (`NO_CHANNELS`)."""
        on = self._profile().channels
        return [
            c for c in channels if (on.board_search if c == "board_search" else on.inbox if c == "email_alert" else on.watchlist)
        ]

    def _start_runs(self, channels: list[str], *, scheduled: bool) -> dict[str, str]:
        # 15 Dec (M45): no new search or intake run while an admin has searching killed (`services.kill`).
        if kill.killed("search"):
            raise ApiError(503, "SEARCH_PAUSED", kill.words("search"))
        self.settle()
        active = self.s.scalars(select(IntakeRunRow.channel).where(IntakeRunRow.status == "running")).first()
        if active is not None:
            raise ApiError(409, "RUN_ACTIVE", f"{_run_name(active)} already running. Wait for it to finish or cancel it.")
        enabled = self.enabled_channels(channels)
        if not enabled:
            raise ApiError(422, "NO_CHANNELS", "Turn on at least one channel in your search profile.")
        if "board_search" in enabled and (refused := self._search_refusal()) is not None:
            # 15 Dec (M47): the plan's searches a day, scheduled and manual alike. A person's click is
            # refused; a schedule leaves the search out and still runs the free channels.
            enabled = [c for c in enabled if c != "board_search"]
            if not scheduled or not enabled:
                raise refused
        if not scheduled:
            self._assert_budget()
        ids: dict[str, str] = {}
        for channel in enabled:
            run = IntakeRunRow(
                id=f"run-{self._next_id()}",
                channel=channel,
                status="running",
                started_at=iso(self.now),
                progress=0,
                phase="searching",
                done=0,
                total=0,
                queries=0,
                results=0,
                new_jobs=0,
                credits_used=0,
                credits_saved=0,
                errors=[],
                duration_ms=RUN_MS[channel],
                settled=False,
            )
            self.s.add(run)
            ids[channel] = run.id
        self.s.flush()
        # 15 Dec (M46): sent when the runs' rows commit.
        capture("search_started", {"channels": len(ids), "scheduled": scheduled}, session=self.s)
        return ids

    def start_rescore_if_idle(self, scope: str = "board") -> str | None:
        """Start a re-scoring pass, or say why not (CV-08, SCH-02).

        Returns the run id, or `None` when it didn't start. **Never raises**, which is the whole
        design: this is called from `put_cv`, and saving a CV must not fail because a search
        happens to be running or because the week's model budget is spent. Both of those are
        reasons to not score right now, not reasons to lose someone's CV.

        Skipping is safe rather than silent. Every stored score is already marked `stale` on the
        read path (see `_stale_score`), so the shortlist says so; and the next ordinary run picks
        the work up anyway, because `judge` now asks `jobs_needing_score` rather than scoring only
        what it just found. This run is the thing that makes it *prompt*, not the thing that makes
        it happen.
        """
        self.settle()
        if self.s.scalar(select(func.count()).select_from(IntakeRunRow).where(IntakeRunRow.status == "running")):
            logfire.info("Not re-scoring yet: a run is already active")
            return None
        if not self.jobs_needing_score(cv_version=self.cv().version, model=self.scoring_model(), scope=scope):
            # A fresh install, or a CV edit that changed nothing a score depends on. Either way a
            # run row here would be a progress bar for no work.
            logfire.info("Nothing to re-score")
            return None
        try:
            self._assert_budget()  # COST-01: a person's action, so it refuses rather than overspends
        except ApiError:
            logfire.info("Not re-scoring: this week's model budget is spent")
            return None
        return self._start_scoring_run("rescore")

    def start_rescore(self, scope: str = "board") -> RunIds:
        """ "Re-score the other N jobs" (18 Nov): the board's stale scores, when a person asks.

        Raises, unlike `start_rescore_if_idle`: this is a button, and a button that silently does
        nothing is worse than one that says why it can't.
        """
        self.settle()
        active = self.s.scalars(select(IntakeRunRow.channel).where(IntakeRunRow.status == "running")).first()
        if active is not None:
            raise ApiError(409, "RUN_ACTIVE", f"{_run_name(active)} already running. Wait for it to finish or cancel it.")
        if not self.jobs_needing_score(cv_version=self.cv().version, model=self.scoring_model(), scope=scope):
            raise ApiError(409, "NOTHING_TO_SCORE", "Every job here already has an up-to-date score.")
        self._assert_score_room()
        self._assert_budget()  # COST-01
        return RunIds(run_ids=[self._start_scoring_run("rescore")])

    def start_score_more(self) -> RunIds:
        """ "Find more" (SRCH-26): the next 8–12 — the unscored backlog, then the queue, then the
        plan's unsent searches (`intake.find_more`).

        The twin of `start_rescore_if_idle` and the opposite in one way that matters: **this one
        raises.** A re-score is a side effect of saving a CV, so it declines rather than cost
        someone their CV; this is a button whose entire purpose is to find more jobs, and a
        button that silently does nothing is worse than one that says why it can't.
        """
        self.settle()
        active = self.s.scalars(select(IntakeRunRow.channel).where(IntakeRunRow.status == "running")).first()
        if active is not None:
            raise ApiError(409, "RUN_ACTIVE", f"{_run_name(active)} already running. Wait for it to finish or cancel it.")
        # In demo mode there is no search to fall back on (DEMO-02), so an empty backlog is the end.
        if get_settings().wera_demo_mode and not self.jobs_needing_score(
            cv_version=self.cv().version, model=self.scoring_model()
        ):
            raise ApiError(409, "NOTHING_TO_SCORE", "Every job on your list has an up-to-date score. Run a search to find more.")
        self._assert_score_room()
        self._assert_budget()  # COST-01
        if self._searches_used_up():
            near = self.count_near_misses()
            hint = (
                f" {near} near miss{'' if near == 1 else 'es'} — close to your titles but not one of them — "
                "are listed first under the hidden jobs; bring back any you want scored."
                if near
                else ""
            )
            raise ApiError(
                409,
                "SEARCH_USED_UP",
                "Every search for this profile has been sent today and nothing is waiting to be scored."
                f"{hint} To search further, add titles to your profile or regenerate it.",
            )
        return RunIds(run_ids=[self._start_scoring_run("score_more")])

    def _searches_used_up(self) -> bool:
        """SRCH-26: nothing for "Find more" to do — no backlog, an empty queue, every tier sent.

        Runs 73–75 on 14 Nov each started, sent nothing and failed with "found 0 of the 8": a
        button that spends a run to say what was knowable before it. Fails open: with Redis
        down, or the job APIs never asked, the run goes ahead and reports for itself.
        """
        from ..sources import targets

        if get_settings().wera_demo_mode:
            return False
        if self.jobs_needing_score(cv_version=self.cv().version, model=self.scoring_model()):
            return False
        if self.count_jobs("preview"):
            return False  # 21 Nov: "Find more" reads the best previews once every tier is sent
        try:
            queue = targets.TargetQueue(targets.connect(), self.plan_key(), pool=self.pool_key(), reader=self.reader_key())
            planned, _ = self.search_queries(refresh=False, probe=False)
            countries = {q.gl for q in planned if q.gl}
            if queue.size(accept=lambda t: not t.country or not countries or t.country in countries):
                return False
            sent = queue.tiers_sent()
        except Exception:  # noqa: BLE001 — not knowing is not "used up"
            return False
        tiers = {q.tier for q in planned}
        return bool(tiers) and {0, *tiers} <= sent

    def _start_scoring_run(self, channel: str, *, phase: str = "scoring", total: int = 0) -> str:
        """One `intake_runs` row for a pass that only scores — no channel, no credits, no fetching."""
        run = IntakeRunRow(
            id=f"run-{self._next_id()}",
            channel=channel,
            status="running",
            started_at=iso(self.now),
            progress=0,
            # Straight to `scoring`: there is nothing to search for. The bar is honest from the
            # first poll rather than sitting in a phase this run never enters.
            phase=phase,
            done=0,
            total=total,
            queries=0,
            results=0,
            new_jobs=0,
            credits_used=0,
            credits_saved=0,
            errors=[],
            duration_ms=RUN_MS[channel],
            settled=False,
        )
        self.s.add(run)
        self.s.flush()
        return run.id

    def get_run(self, run_id: str) -> IntakeRun:
        self.settle()
        run = self.s.get(IntakeRunRow, run_id)
        if run is None:
            raise ApiError(404, "NOT_FOUND", "That run doesn't exist.")
        return IntakeRun(
            id=run.id,
            channel=run.channel,
            status=run.status,
            started_at=run.started_at,
            finished_at=run.finished_at,
            progress=run.progress,
            phase=run.phase,  # type: ignore[arg-type]
            detail=run.detail,
            done=run.done,
            total=run.total,
            queries=run.queries,
            results=run.results,
            new_jobs=run.new_jobs,
            credits_used=run.credits_used,
            credits_saved=run.credits_saved,
            local_pages=run.local_pages,
            fallback_pages=run.fallback_pages,
            queued=run.queued or 0,
            # The Harvester's round: the screen re-reads the shortlist each time one lands. From the
            # code rather than the row, because it is how scoring is handed out *now*.
            batch_size=BATCH,
            errors=[RunError.model_validate(e) for e in run.errors],
            refusals=list(run.refusals or []),
            stage_progress=run.stage_progress or 0,
            log=[RunStep.model_validate(step) for step in run.log or []],
            previews=self._preview_tally(run),
        )

    def _preview_tally(self, run: IntakeRunRow) -> PreviewReadTally | None:
        if run.channel != "read_previews":
            return None
        return PreviewReadTally.model_validate(get_kv(self.s, preview_reads.tally_key(run.id)) or {})

    # ---- reading previews in bulk (23 Nov, SRCH-26, SRCH-32) ----

    def start_read_previews(self, body: PreviewsReadIn) -> tuple[str, list[str]]:
        """`POST /jobs/previews/read`: the run row for reading these previews, and which, in order.

        `best`: the best N the section lists, following its switch (`list_previews`, those in the
        person's places first); `ids`: exactly those still previews, in the order given. Refused,
        like "Find more", while a run is going, when today's scoring limit is used up (MATCH-05)
        or this week's model budget is spent (COST-01) — before anything is read.
        """
        self.settle()
        active = self.s.scalars(select(IntakeRunRow.channel).where(IntakeRunRow.status == "running")).first()
        if active is not None:
            raise ApiError(409, "RUN_ACTIVE", f"{_run_name(active)} already running. Wait for it to finish or cancel it.")
        if body.ids is not None:
            waiting = {
                r.id for r in self.s.scalars(select(JobRow).where(JobRow.id.in_(body.ids), JobRow.status == "preview")).all()
            }
            ids = [i for i in dict.fromkeys(body.ids) if i in waiting]
        else:
            ids = [j.id for j in self.list_previews(limit=body.best)]
        if not ids:
            raise ApiError(409, "NOTHING_TO_READ", "Those have all been read or decided on already.")
        self._assert_score_room()
        self._assert_budget()  # COST-01
        run_id = self._start_scoring_run("read_previews", phase="harvesting", total=len(ids))
        set_kv(self.s, preview_reads.tally_key(run_id), PreviewReadTally().model_dump(mode="json"))
        return run_id, ids

    def cancel_run(self, run_id: str) -> IntakeRun:
        self.settle()
        run = self.s.get(IntakeRunRow, run_id)
        if run is None:
            raise ApiError(404, "NOT_FOUND", "That run doesn't exist.")
        if run.status == "running":
            run.status, run.settled = "cancelled", True
            run.finish(self.now)
        return self.get_run(run_id)

    # ---- CV and profile (CV-01…07, PRF-01…03) ----

    def cv_lines(self) -> dict[str, CvLine]:
        return {k: CvLine.model_validate(v) for k, v in cv_line_index(self.cv()).items()}

    # Everything a CV is upstream of, newest dependency first so a foreign key is never left
    # pointing at a deleted row. SQLite doesn't enforce them by default and Postgres does, so the
    # order is load-bearing on one of the two backends and free on the other.
    #
    # Deliberately absent, and each for its own reason:
    #
    # * `llm_calls` — the money. It is the ledger the weekly budget reads (COST-01), so clearing
    #   it would hand back spend that really happened and let a test afternoon run past the cap.
    # * `kv` — holds `counter`, which `_next_id` increments. Resetting it would make a new
    #   application reuse a dead one's id, and with it a dead one's paused graph thread.
    # * `master_cv`, `contact`, `search_profile`, `settings` — the person, not their job list.
    #   The CV being saved is the whole point of the operation.
    # * `intake_runs` — the other ledger. Firecrawl credits are counted from the runs that spent
    #   them (`credits_this_week`), so deleting the runs handed the week's credits back, and a
    #   cleared list could spend the weekly cap again. Running ones are cancelled instead.
    # `decisions` stays (MATCH-11, 15 Nov): what someone has turned down and taken is what WERA
    # learns from, and a new CV changes what fits, not what they want. Each row carries the CV
    # version it was made against and a snapshot of its job, so it needs no job row to be read.
    RESET_TABLES = (DocumentRow, ApplicationRow, FitReportRow, JobRow, CrawlCacheRow)

    def clear_preview(self) -> JobsCleared:
        """What "Clear jobs" would remove, so the confirm can name it before anything goes."""
        self._assert_clear_allowed()
        return JobsCleared(
            jobs=self.s.scalar(select(func.count()).select_from(JobRow)) or 0,
            applications=self.s.scalar(select(func.count()).select_from(ApplicationRow)) or 0,
            documents=self.s.scalar(select(func.count()).select_from(DocumentRow)) or 0,
        )

    def clear_jobs(self) -> JobsCleared:
        """SRCH-27: the testing control — every job and everything built on one, gone, so the next
        search starts from an empty screen. The same operation a CV upload runs when
        a person starts fresh on a new CV (`reset_job_world`), or on demand.

        Refused unless `allow_clear_jobs` is set. **That setting is for single-user testing and must
        be off before accounts exist**: someone else's applications are not a test fixture.
        """
        self._assert_clear_allowed()
        counts = self.reset_job_world(reason="Clear jobs")
        if not get_settings().wera_demo_mode:
            # The discovery queue and the week of rejections go too, or the next search would hand
            # the Harvester postings found before the clear and skip ones it turned down then.
            # Best effort: a stopped Redis has nothing in it to clear.
            from ..sources import targets

            try:
                targets.clear_all(targets.connect())
            except ApiError as exc:
                logfire.warn("Clear jobs left Redis alone: {code}", code=exc.code)
        return JobsCleared(
            jobs=counts[JobRow.__tablename__],
            applications=counts[ApplicationRow.__tablename__],
            documents=counts[DocumentRow.__tablename__],
        )

    # The statuses an audit may change. A job someone rejected, or one already closed, archived or
    # hidden, has nothing to gain from a new reason; one with an application is flagged instead.
    AUDITABLE = ("new", "shortlisted", "snoozed")
    NOT_A_POSTING = {
        "listing": "Not a job posting: a page of results",
        "closed": "Not a job posting: the page is gone",
        "other": "Not a job posting",
        "scheme": filters.SCHEME,
    }
    TOO_THIN = "Not a job posting: too little description to judge"

    def audit_listings(self, *, apply: bool = False) -> list[dict[str, str]]:
        """SRCH-21 applied to what is already saved: the jobs that are really a results page, a
        category, a company profile, a blog post or a dead page.

        Each is hidden with its reason when `apply` is set, never deleted, so the decision can be
        undone from the Jobs screen. A job with an application is only flagged: hiding it would
        hide work in progress, and the person should decide what happens to that pack.
        """
        from ..sources.postings import classify, is_closed_page

        reasons = self.NOT_A_POSTING
        applied = set(self.s.scalars(select(ApplicationRow.job_id).where(ApplicationRow.status != "discarded")))
        found: list[dict[str, str]] = []
        for row in self.s.scalars(select(JobRow).order_by(JobRow.first_seen)).all():
            job = self._job(row)
            kind = classify(job.apply_url or "", title=job.title)
            if kind == "posting" and is_closed_page(job.title, ""):
                kind = "closed"
            if kind == "posting" and filters.scheme_reason(job):
                kind = "scheme"  # 20 Nov: a paid trading scheme or a visa offer
            if kind == "posting":
                continue
            if row.id in applied or job.status == "in_application":
                action = "flagged: has an application"
            elif job.status not in self.AUDITABLE:
                action = f"left alone: already {job.status}"
            else:
                action = "hidden" if apply else "would hide"
                if apply:
                    job.status, job.hidden_reason = "hidden", reasons[kind]
                    save_job(self.s, job)
            found.append(
                {
                    "id": row.id,
                    "kind": kind,
                    "status": job.status,
                    "action": action,
                    "title": job.title,
                    "url": job.apply_url or "",
                }
            )
        self.s.flush()
        if apply:
            logfire.info("Audited saved jobs: {count} aren't postings", count=len(found))
        return found

    def dedupe_saved(self, *, apply: bool = False) -> list[dict[str, str]]:
        """NORM-06 across sites, applied to what was saved before `upsert_jobs` checked for it.

        Copies are grouped (bebee's copy of a Built In posting of an Ashby job is one group of
        three). The one kept is the one with an application, then a visible one, then the one with
        the employer's own link (`dedupe.link_rank`), then the first seen; it takes every other's
        sources and the best link. The others are hidden as duplicates of it — never deleted.

        Left out: what isn't a posting (a results page hidden by `audit_listings`) and earlier
        duplicates. Only flagged: a group in which two copies have an application, or two copies
        are on the same site — two links on one site are two jobs, so the group joined two.
        """
        from ..domain.dedupe import _host

        applied = set(self.s.scalars(select(ApplicationRow.job_id).where(ApplicationRow.status != "discarded")))
        by_company: dict[str, list[Job]] = {}
        for row in self.s.scalars(select(JobRow).order_by(JobRow.first_seen)).all():
            job = self._job(row)
            if (job.hidden_reason or "").startswith(("Not a job posting", "Duplicate")):
                continue
            by_company.setdefault(dedupe.employer_key(row.company, row.title), []).append(job)

        def busy(job: Job) -> bool:
            return job.id in applied or job.status == "in_application"

        def rank(job: Job) -> tuple[int, int, int, str]:
            return (-int(busy(job)), int(job.status == "hidden"), -dedupe.link_rank(job), job.first_seen)

        found: list[dict[str, str]] = []
        for group in by_company.values():
            parent = {job.id: job.id for job in group}

            def root(job_id: str, parent: dict[str, str] = parent) -> str:
                while parent[job_id] != job_id:
                    job_id = parent[job_id]
                return job_id

            for i, left in enumerate(group):
                for right in group[i + 1 :]:
                    if dedupe.is_copy_elsewhere(left, right):
                        parent[root(right.id)] = root(left.id)
            clusters: dict[str, list[Job]] = {}
            for job in group:
                clusters.setdefault(root(job.id), []).append(job)
            for members in clusters.values():
                if len(members) < 2:
                    continue
                keep, *copies = sorted(members, key=rank)
                hosts = [_host(m.apply_url) for m in members]
                if len(set(hosts)) < len(hosts):
                    action = "flagged: two postings on one site"
                elif sum(busy(m) for m in members) > 1:
                    action = "flagged: two have an application"
                else:
                    action = "merged" if apply else "would merge"
                    if apply:
                        for copy in copies:
                            dedupe.merge_sources(keep, copy)
                            copy.status = "hidden" if copy.status in self.AUDITABLE else copy.status
                            copy.hidden_reason = f"Duplicate: the same job as {keep.id}, seen on another site"
                            save_job(self.s, copy)
                        save_job(self.s, keep)
                found.append(
                    {
                        "action": action,
                        "title": keep.title,
                        "company": keep.company,
                        "keep": keep.id,
                        "keep_url": keep.apply_url or "",
                        "copies": " | ".join(c.apply_url or c.id for c in copies),
                    }
                )
        self.s.flush()
        if apply:
            logfire.info("Merged {count} group(s) of one job seen on several sites", count=len(found))
        return found

    # A description read as page text before 13 Nov kept the page's layout as lines of one space;
    # Firecrawl's Markdown and the feeds never have them. This many is that read, not a stray one.
    LAYOUT_LINES = 10

    def summarise_job(self, job_id: str) -> ScoredJob:
        """`job.summary`, on click (18 Nov): one fast-tier call, kept on the job until its post
        changes (`current_view` hides a stale one), so a second click is free. It doesn't count
        against the daily scoring limit — it reads one post for the person who asked."""
        from ..nodes import fit
        from ..schemas.jobs import JobSummary
        from ..schemas.llm_outputs import SUMMARY_LIMITS, JobSummaryOutput

        self.settle()
        row = self._job_row(job_id)
        job = self._job(row)
        if not job.description_md:
            raise ApiError(409, "NO_DESCRIPTION", "This job has no description to summarise. Paste the post in to get one.")
        if job.summary is None:
            self._assert_budget()
            out = structured(
                self.s,
                "job.summary",
                JobSummaryOutput,
                {"job": fit._job_block(job)},
                context={"post": job.description_md, "title": job.title, "company": job.company},
            )
            if not out.gist and not any(getattr(out, name) for name in SUMMARY_LIMITS):
                raise ApiError(
                    502,
                    "SUMMARY_UNSUPPORTED",
                    "The summary didn't hold up against the post, so none is shown. Try again, or read the post.",
                )
            job.summary = JobSummary(
                **out.model_dump(), job_hash=fit.job_hash(job), model=self._settings()["models"]["fast"], created_at=iso(self.now)
            )
            save_job(self.s, job)
        return self.get_job(job_id)

    # 4 Dec (M13): the languages a job ad can be translated into (`Settings.language`), by name as
    # the prompt asks for them.
    TRANSLATE_TO = {"en": "English", "de": "German", "fr": "French", "es": "Spanish"}
    # A longer ad's translation needs more room than the task's ceiling: about a token for every two
    # characters of the ad, up to this. Only the tokens used are billed.
    TRANSLATE_MAX_TOKENS = 8000

    @staticmethod
    def _translation_key(job_id: str, to: str, job_hash: str = "") -> str:
        """`translation:{job id}:{to}:{8 of the job's hash}` — under `kv`'s 64 characters, so a job
        id too long for it goes in hashed. Without a hash, the prefix of every one for (job, to)."""
        import hashlib

        jid = job_id if len(job_id) <= 36 else hashlib.sha256(job_id.encode()).hexdigest()[:16]
        return f"translation:{jid}:{to}:{job_hash[:8]}"

    def translate_job(self, job_id: str, to: str | None = None) -> JobTranslationOut:
        """`job.translate`, on click (4 Dec, M13): the ad in `to` (the person's language when not
        given), as Markdown. One fast-tier call, kept in `kv` under the job's hash, so a second click
        is free and a changed post is translated afresh. Scoring, keywords and packs keep reading
        the original; nothing on the job changes but its `language`, read again from the ad.

        409 `SAME_LANGUAGE` when the ad is already in `to`; 422 `NO_DESCRIPTION` when there is no ad.
        """
        from sqlalchemy import delete

        from ..nodes import fit
        from ..schemas.llm_outputs import JobTranslation

        self.settle()
        target = to or self._settings().get("language") or "en"
        if target not in self.TRANSLATE_TO:
            raise ApiError(422, "BAD_LANGUAGE", "WERA translates job ads into English, German, French or Spanish.")
        row = self._job_row(job_id)
        job = self._job(row)  # `current_view` reads the ad's language again
        if not job.description_md:
            raise ApiError(422, "NO_DESCRIPTION", "This job has no description to translate. Paste the post in to get one.")
        if row.data.get("language") != job.language:  # the backfill, kept
            row.data = {**row.data, "language": job.language}
        if job.language == target:
            raise ApiError(409, "SAME_LANGUAGE", f"This ad is already in {self.TRANSLATE_TO[target]}.")
        key = self._translation_key(job.id, target, fit.job_hash(job))
        kept = get_kv(self.s, key)
        if isinstance(kept, dict) and kept.get("text"):
            return JobTranslationOut(text=kept["text"], from_=job.language, to=target, cached=True)
        self._assert_budget()
        source = job.description_md
        ceiling = max(wera().task("job.translate").max_tokens, min(self.TRANSLATE_MAX_TOKENS, len(source) // 2))
        out = structured(
            self.s,
            "job.translate",
            JobTranslation,
            {"ad": untrusted("job ad", source), "language": self.TRANSLATE_TO[target]},
            context={"source": source, "to": target},
            max_tokens=ceiling,
        )
        # A post that changed leaves its old translations behind; only the current one is kept.
        prefix = self._translation_key(job.id, target)
        self.s.execute(delete(KvRow).where(KvRow.user_id == account_of(self.s), KvRow.key.like(f"{prefix}%"), KvRow.key != key))
        set_kv(
            self.s,
            key,
            {
                "text": out.text,
                "from": job.language,
                "to": target,
                "model": self._settings()["models"]["fast"],
                "createdAt": iso(self.now),
            },
        )
        self.s.flush()
        return JobTranslationOut(text=out.text, from_=job.language, to=target, cached=False)

    def reformat_saved(self) -> tuple[int, int]:
        """Stores every saved job's description view under the current formatter. Returns how
        many were rewritten and how many there are. Nothing a score reads changes."""
        changed = total = 0
        for row in self.s.scalars(select(JobRow)).all():
            total += 1
            before = row.data.get("descriptionView")
            data = current_view(Job.model_validate(row.data)).model_dump(mode="json")
            if data.get("descriptionView") != before:
                row.data = data
                changed += 1
        self.s.flush()
        return changed, total

    def recode_countries(self, *, apply: bool = False) -> tuple[Counter, int]:
        """Every saved job's country as an ISO code (19 Nov), as a job saved today gets it.

        Returns the count per code ("" for those WERA can't place) and how many would change.
        Only `location.country` changes; the words stay in `location.raw`.
        """
        from ..domain import places

        by_code: Counter = Counter()
        changed = 0
        for row in self.s.scalars(select(JobRow)).all():
            location = row.data.get("location") or {}
            code = places.country_code(location.get("raw") or "", location.get("country"))
            by_code[code or ""] += 1
            if code != location.get("country"):
                changed += 1
                if apply:
                    row.data = {**row.data, "location": {**location, "country": code}}
        self.s.flush()
        return by_code, changed

    def respell_cities(self, *, apply: bool = False) -> tuple[Counter, int]:
        """Every saved job's city in one spelling (19 Nov), as a job saved today gets it.

        "london" and "London" were two places on the Jobs screen. Returns how many jobs go from
        each spelling to each ((old, new) → count) and how many jobs there are in all. Only
        `location.city` changes: the words stay in `location.raw`, and `dedupe_key` is left alone
        (it lowercases the city, and a key that moved would stop a re-read matching the saved job).
        """
        from ..sources.normalise import city_of

        moves: Counter = Counter()
        rows = self.s.scalars(select(JobRow)).all()
        for row in rows:
            location = row.data.get("location") or {}
            # 20 Nov: and no city at all for words that name no place ("Hybrid", "Not stated").
            city = city_of(location.get("city"), location.get("country"))
            if city != location.get("city"):
                moves[(location.get("city"), city)] += 1
                if apply:
                    row.data = {**row.data, "location": {**location, "city": city}}
        self.s.flush()
        return moves, len(rows)

    def name_employers(self, *, apply: bool = False) -> Counter:
        """Every saved job under its employer's name, as a job saved today is (20 Nov).

        An agency's repost that names its employer ("Investment Banking Analyst, M&A - Citi" from
        eFinancialCareers) becomes the employer's job with the agency in `posted_by`, and a company
        written all in capitals reads in ordinary case. Returns (old company, new company) → jobs.
        `dedupe_key` is left alone, as `respell_cities` leaves it: a key that moved would stop a
        re-read matching the saved job.
        """
        from ..domain import dedupe
        from ..domain.text import display_case

        moves: Counter = Counter()
        for row in self.s.scalars(select(JobRow)).all():
            company, title = str(row.data.get("company") or ""), str(row.data.get("title") or "")
            update: dict[str, str] = {}
            if (employer := dedupe.employer_named(company, title)) is not None and not row.data.get("postedBy"):
                update = {"postedBy": company, "title": dedupe.bare_title(company, title), "company": employer}
            elif (bare := dedupe.bare_title(company, title)) != title:
                update = {"title": bare}  # the poster's own name off the end of its title
            shown = display_case(update.get("company", company), brand=True)
            if shown != update.get("company", company) or update:
                update["company"] = shown
            if not update:
                continue
            moves[(company, update["company"])] += 1
            if apply:
                row.data = {**row.data, **update}
                row.company = update["company"]
                row.title = update.get("title", row.title)
        self.s.flush()
        return moves

    def tidy_saved(self, *, apply: bool = False) -> list[dict[str, str]]:
        """Today's reading rules applied to what was saved before them (12 Nov review).

        * A posting date more than a day ahead is dropped (`normalise.dated`): three Gradcracker
          reads had stored the application deadline.
        * A description read as page text loses its layout lines and the site's menus above the
          job (`ats_feeds.without_leading_chrome`). Needed here because a re-read can't do it: a
          merge keeps the longer description, and the trimmed one is shorter.

        Nothing is deleted, and the job keeps its status and score. Returns one row per change.
        """
        from ..sources.ats_feeds import without_layout_lines, without_leading_chrome
        from ..sources.normalise import dated

        found: list[dict[str, str]] = []
        for row in self.s.scalars(select(JobRow).order_by(JobRow.first_seen)).all():
            job = self._job(row)
            changes: list[str] = []
            if job.posted_at and dated(job.posted_at, self.now)[0] is None:
                changes.append(f"posting date {job.posted_at[:10]} is in the future")
                job.posted_at, job.posted_precision = None, "unknown"
            text = job.description_md or ""
            if sum(1 for line in text.split("\n") if line.strip() in ("", "-") and line) >= self.LAYOUT_LINES:
                tidied = without_layout_lines(text)
                # The menus only on a page WERA read as text. An employer's feed is its own words
                # from the first line, and may well open on a run of short facts.
                if job.ats is None:
                    tidied = without_leading_chrome(tidied)
                kind = "menus and layout" if len(tidied) < len(without_layout_lines(text)) else "layout lines"
                changes.append(f"{kind}: description {len(text):,} → {len(tidied):,} characters")
                job.description_md = tidied
            if not changes:
                continue
            if apply:
                save_job(self.s, job)
            found.append({"id": row.id, "title": job.title, "company": job.company, "change": "; ".join(changes)})
        self.s.flush()
        if apply and found:
            logfire.info("Tidied {count} saved job(s)", count=len(found))
        return found

    def _jobs_without_description(self, status: str, *, unmatched: bool = False) -> list[tuple[str, Job]]:
        """Every job of one status, read without `descriptionMd` and `descriptionView` — most of a
        row's size, and only the scheme check (`filters.scheme_reason`) reads them (M27).

        On Postgres from the stored `brief` column (migration 0028): taking the keys off `data` in
        the query still unpacked every row's whole JSON, 3.4–6.6 s for 3,551 rows. `unmatched` (9 Dec,
        M34): only the jobs no corpus posting stands behind (`posting_id` null)."""
        if self.s.get_bind().dialect.name == "postgresql":
            data = literal_column("jobs.brief", Json)
        else:
            data = func.json_remove(JobRow.data, "$.descriptionMd", "$.descriptionView", type_=Json)
        where = [JobRow.status == status, *([JobRow.posting_id.is_(None)] if unmatched else [])]
        return [
            (job_id, Job.model_validate({**raw, "descriptionMd": None}))
            for job_id, raw in self.s.execute(select(JobRow.id, data).where(*where)).all()
        ]

    def _job_rows(self, job_ids: list[str]) -> list[JobRow]:
        """These jobs' rows, read in batches."""
        rows: list[JobRow] = []
        for start in range(0, len(job_ids), 500):
            rows += self.s.scalars(select(JobRow).where(JobRow.id.in_(job_ids[start : start + 500]))).all()
        return rows

    def refilter_hidden(self, *, apply: bool = False, profile: SearchProfile | None = None, unmatched: bool = False) -> list[Job]:
        """MATCH-01 again, over the jobs it hid: the ones today's filters and profile would keep.

        `unmatched` (9 Dec, M34): only the hidden jobs no corpus posting stands behind — in corpus mode
        the rest are judged again by the corpus re-match (`refilter_where`).

        For when a filter was wrong or the profile changed — a profile reading "London, UK" once hid
        London jobs whose posting said "London, England" (fixed 11 Nov). A job brought back is
        unscored, so it joins the backlog "Find more" scores first; nothing is deleted either way.
        Only jobs hidden by the filters are considered: a decision a person made stays made.

        A job comes back only if it would get in today (SRCH-21, SRCH-23), not just past the
        filters: the first refilter (12 Nov) brought back a Gradcracker results page and seven
        summaries too thin to judge, saved before those checks existed. One that fails is left
        hidden with the reason that now applies, so it isn't offered again.
        """
        from ..sources.harvest import MIN_DESCRIPTION
        from ..sources.postings import classify

        brought: list[Job] = []
        profile = profile or self._profile()
        # 7 Dec (M27): a "where" change took 65–90 s with ~3,500 hidden jobs — every row read with
        # its description (~50 MB over the pooler) and every title embedded one Redis round trip at
        # a time (1,304 `MGET`s, 57 s). Now the titles are warmed in one batch, and the jobs are read
        # first without their description. Only the scheme check reads it, and its answer depends on
        # the job alone, so a job still hidden for the reason it was saved with is settled there;
        # the rest — a new reason, or none — are read in full and judged as before.
        light = [
            (job_id, job)
            for job_id, job in self._jobs_without_description("hidden", unmatched=unmatched)
            # A posting that isn't a job, or one scored under the fit bar, wasn't hidden by the
            # filters, so passing them now is no reason to bring it back.
            if job.hidden_reason and not job.hidden_reason.startswith(("Not a job posting", filters.FIT_BELOW))
        ]
        filters.warm([job.title for _, job in light], profile)
        unsettled = [job_id for job_id, job in light if filters.hidden_reason(job, profile, self.now) != job.hidden_reason]
        rows = self._job_rows(unsettled)
        for row in rows:
            job = self._job(row)
            reason = filters.hidden_reason(job, profile, self.now)
            if reason is not None:
                # Still hidden, but perhaps for a better-worded reason — a near miss, since 14 Nov.
                if apply and reason != job.hidden_reason:
                    job.hidden_reason = reason
                    save_job(self.s, job)
                continue
            kind = classify(job.apply_url or "", title=job.title)
            if kind != "posting" or len(job.description_md or "") < MIN_DESCRIPTION:
                if apply:
                    job.hidden_reason = self.NOT_A_POSTING.get(kind, self.TOO_THIN)
                    save_job(self.s, job)
                continue
            brought.append(job)
            if apply:
                job.status, job.hidden_reason = "new", None
                save_job(self.s, job)
        # 7 Dec: a job brought back writes `status` and `data`, one reworded only `data`, and the
        # flush batches only neighbouring rows of the same shape — mixed, it was ~110 UPDATEs one
        # round trip at a time, 5.2 s of a 12.4 s save. Every changed row writes both, so it's one.
        for row in rows:
            if inspect(row).attrs.data.history.has_changes():
                flag_modified(row, "status")
        self.s.flush()
        if apply and brought:
            logfire.info("Brought back {count} job(s) the filters no longer hide", count=len(brought))
        return brought

    def _assert_clear_allowed(self) -> None:
        if not wera().allow_clear_jobs:
            raise ApiError(403, "CLEAR_JOBS_OFF", "Clearing jobs is turned off (allow_clear_jobs in config/wera.yaml).")
        # M2: clearing deletes the account's whole shortlist, so only an admin may; an ordinary
        # account never gets it, however the config is set.
        if not is_admin(self.s):
            raise ApiError(403, "NOT_ADMIN", "Only an admin can clear jobs.")

    def reset_job_world(self, *, reason: str = "a new CV", keep_shared: bool = False) -> dict[str, int]:
        """Delete every job, score, decision, application and pack, and the crawl cache with them.

        What starting fresh on a new CV does, and the operation that makes "upload a CV
        and see how the whole service handles it" repeatable. Returns a row count per table so
        the caller can say what it removed rather than clearing someone's work silently.

        **Delete, not archive**, and that is forced rather than chosen: `known_apply_urls` reads
        *every* job row whatever its status, so an archived job's URL is still a URL that
        `firecrawl_search` skips (SRCH-05). Archiving would leave a clean screen behind which the
        next search quietly found nothing — the opposite of a fresh start, and the failure would
        look like the search being broken.

        **The crawl cache goes too** (SRCH-10), for the same reason: a cached search comes back
        without running, so leaving it would mean the first thing tested after a reset is the
        cache rather than the search.

        Paused graph threads are left where they are. A thread is keyed on an application id and
        `_next_id` never reuses one, so an orphan is inert — and unlinking the checkpoint file
        out from under the connections currently holding it open would be a real bug in exchange
        for tidiness nobody can see.

        `keep_shared` (4 Dec) leaves the crawl cache: it is every account's, not this one's, and one
        person starting fresh must not cost the others theirs. The tables deleted here are account
        rows, scoped to the account in context like every other statement (`db.session`).
        """
        self.settle()
        # A run holding jobs that are about to disappear has nothing left to do. Cancelled rather
        # than left running, because `start_rescore_if_idle` and `start_score_more` both refuse
        # while one is active — so a run abandoned here would block the next search instead.
        for run in self.s.scalars(select(IntakeRunRow).where(IntakeRunRow.status == "running")).all():
            run.status, run.settled = "cancelled", True
            run.finish(self.now)
        self.s.flush()

        counts: dict[str, int] = {}
        for table in self.RESET_TABLES:
            if keep_shared and table is CrawlCacheRow:
                continue
            counts[table.__tablename__] = self.s.query(table).delete(synchronize_session=False)
        self.s.flush()
        self.s.expire_all()  # the ORM is holding rows that no longer exist
        self.cleared_jobs = counts[JobRow.__tablename__]
        set_kv(self.s, SCORE_WINDOW_KEY, iso(self.now))
        logfire.info("Cleared the job backlog for {reason}: {counts}", reason=reason, counts=counts)
        return counts

    def _settle_summary(self, cv: MasterCV) -> None:
        """TAIL-07 (14 Nov): every CV has a professional profile unless its owner removed WERA's.

        * WERA's summary, edited: the person's now (`generated` cleared). The editor already drops
          the flag on any edit; this catches a client that sends it back with new text.
        * WERA's summary, removed: remembered, and not written again for this person.
        * No summary at all: one is composed from the CV's own lines and guarded
          (`tailor.compose_master_summary`), in the same version — so saving doesn't make two.
        """
        from ..nodes.tailor import compose_master_summary

        # From the saved row, not `self.cv()`: that is a cached object a caller may have edited in
        # place, and comparing an edit with itself would keep WERA's flag on the person's words.
        row = self.s.scalars(select(MasterCvRow).order_by(MasterCvRow.version.desc()).limit(1)).first()
        previous = MasterCV.model_validate(row.data).summary if row is not None else None
        # Edited only when it is the same summary — WERA's, same id — with different words. A CV
        # replacing another (an import, the eval pinning its own) is not an edit of the old one.
        edited = previous is not None and previous.generated and previous.id == (cv.summary.id if cv.summary else None)
        if cv.summary and cv.summary.generated and edited and cv.summary.text.strip() != previous.text.strip():
            cv.summary.generated = None
        if cv.summary and cv.summary.text.strip():
            return
        if previous and previous.generated and previous.text.strip():
            set_kv(self.s, "summaryDeclined", True)
            return
        if get_kv(self.s, "summaryDeclined"):
            return
        composed = compose_master_summary(self.s, cv)
        if composed is not None:
            cv.summary = composed

    def put_cv(self, cv: MasterCV, *, rescore: bool = True, replace: bool = False, fresh: bool | None = None) -> int:
        """Save a new version of the master CV, and re-judge the shortlist against it.

        `rescore=False` is for a caller that owns its own scoring — the eval harness pins a CV
        into a throwaway database and measures scoring itself, so a background pass there would
        spend money on fixtures and race the thing being measured.

        **An edit never deletes anything** (18 Nov). `replace` is a new CV from an upload or import;
        only then may the person choose to start fresh. Starting fresh is an explicit `fresh=True`
        from that person. Anything else keeps the jobs and re-scores them (CV-08). The default is
        keep: a config flag once made it a global choice, which is not a choice an account can make
        for someone else.

        4 Dec: starting fresh no longer needs `allow_clear_jobs`. It was gated there while clearing
        reached past the account (the shared crawl cache with it); it is the account's own jobs now
        (`reset_job_world(keep_shared=True)`), so it is that person's choice on their new CV, as the
        user asked. The Settings "Clear jobs" control keeps the gate.
        """
        start_fresh = replace and bool(fresh)
        ids = [
            *([cv.summary.id] if cv.summary else []),
            *[x for r in [*cv.experience, *cv.projects] for x in [r.id, *(b.id for b in r.bullets)]],
            *[e.id for e in cv.education],
        ]
        dupes = sorted({i for i in ids if ids.count(i) > 1}, key=ids.index)
        if dupes:
            raise ApiError(422, "VALIDATION", f"Every id must be unique. Duplicated: {', '.join(dupes)}")
        # An imported CV may carry a date WERA couldn't read (see `Role.start`). It is allowed
        # to arrive that way and not to be stored that way for a job: freshness and the experience
        # sub-score both read these, so a blank start would quietly distort every later score.
        # The path matches what the editor keys its field errors on, so it lands on the row.
        #
        # 4 Dec: a project may stay undated. Nothing scores a project's dates (`nodes.ats` and the
        # fit rubric read `experience`), the export prints none when there's no start, and CVs
        # often list projects without them: a CS CV's three projects blocked its save three times.
        blank = {
            f"experience.{i}.start": r.org or r.title or f"entry {i + 1}" for i, r in enumerate(cv.experience) if not r.start
        }
        if blank:
            # 3 Dec: the message names the entry. It said "experience.0.start: …", which reads as a
            # fault in WERA rather than a month the person can type in (the editor still keys its
            # field errors on the path, so the row lights up as before).
            name = next(iter(blank.values()))
            more = f", and {len(blank) - 1} more" if len(blank) > 1 else ""
            raise ApiError(
                422,
                "VALIDATION",
                f"Add the month “{name}” started, under Experience{more}: WERA couldn't read it from your CV.",
                {path: "Add the month this started" for path in blank},
            )
        # 6 Dec: an end too. `Role.end` takes a blank for an undated project; a job still needs one,
        # or "present", for the same reason as its start.
        open_ended = {
            f"experience.{i}.end": r.org or r.title or f"entry {i + 1}" for i, r in enumerate(cv.experience) if not r.end
        }
        if open_ended:
            name = next(iter(open_ended.values()))
            more = f", and {len(open_ended) - 1} more" if len(open_ended) > 1 else ""
            raise ApiError(
                422,
                "VALIDATION",
                f"Add when “{name}” ended, or tick “present”, under Experience{more}.",
                {path: "Add the year or month this ended, or tick present" for path in open_ended},
            )
        from ..nodes.fit import scoring_fingerprint

        self._settle_summary(cv)
        before = self._saved_cv()
        cv.version = self._cv_version_or_zero() + 1
        if before is not None and not start_fresh and scoring_fingerprint(before) != scoring_fingerprint(cv):
            # 6 Dec (M22): the strength of the CV being replaced, for the trend once its scores are
            # re-scored in place (`cv_strength.remember_previous`).
            from .cv_strength import remember_previous

            remember_previous(self.s, before, now=self.now)
        self.s.add(MasterCvRow(version=cv.version, data=cv.model_dump(mode="json"), saved_at=iso(self.now)))
        if replace:
            # 3 Dec: a new CV, not an edit of this one. Upskills stops counting what was scored or
            # read for the old one (`upskills.imported_at`); nothing is deleted.
            set_kv(self.s, CV_IMPORTED_KEY, iso(self.now))
        elif before is not None:
            self._carry_upskills_notes(before.version, cv.version)
        self.s.flush()
        self._cv_cache = cv

        # CV-08 / SCH-02: a new CV makes every stored fit score a judgement about a document that
        # no longer exists. `fit_reports` has always keyed on `cv_version`, but only the write
        # path read it, so the shortlist went on showing scores from the old CV indefinitely and
        # nothing recomputed them. There are two answers to that and the config picks one.
        #
        # Re-scoring keeps the jobs and re-judges them, which is what a real user wants: their
        # shortlist survives a typo fix. Clearing throws the jobs away so the next search starts
        # from nothing, which is what a single tester wants: each CV gets an independent run at
        # the whole pipeline, and a pack cites bullet ids that a different CV simply doesn't have.
        #
        # Re-scoring is deferred rather than awaited: it is minutes of work and this is a request
        # someone is waiting on. `start_rescore_if_idle` declines instead of raising, so a busy
        # run or a spent budget costs the re-score, never the CV. Clearing is immediate — it is
        # fast, and a half-cleared list is worse than either state.
        if start_fresh:
            self._start_setup_again()
        if rescore and start_fresh:
            self.reset_job_world(keep_shared=True)
            return cv.version
        # 6 Dec (M22): every current job, not the review list alone (scope `"cv"`): the review list,
        # then the board and the jobs the fit bar hid, best previous score first, within the day's
        # allowance and the week's budget. With nothing shortlisted the review list's pass re-scored
        # nothing, and an added skill reached neither the strength score nor the board until the next
        # search. Nothing at all when the save changed nothing the scorer reads (`scoring_fingerprint`).
        run_id = self.start_rescore_if_idle(scope="cv") if rescore else None
        if run_id is not None:
            from ..graphs.intake import run_rescore

            self.defer(lambda: run_rescore(run_id, scope="cv"), name=f"rescore:{run_id}")
        # 6 Dec (M22): the packs' ATS reports measured again against this CV (`remeasure_ats`), which
        # only answered `in_master_cv` for the CV they were drafted against. No model call; after the
        # response, since each one renders its CV file for the page count.
        if self._has_measured_packs():
            self.defer(remeasure_packs, name="ats:remeasure")
        return cv.version

    def _start_setup_again(self) -> None:
        """20 Dec (the user's ruling: the first search comes from the CV just uploaded). Starting fresh
        on a new CV leaves the account where a new one is after its CV step: no search profile and no
        role families, so onboarding (`onboarded()` is false again) suggests roles from this CV and
        builds the profile and the first search from it. A fresh start kept the families ticked for the
        previous CV, and a finance CV's first search brought data jobs. The other answers (countries,
        level, contract, deal-breakers) describe the person, not the CV, and are kept."""
        from . import persona

        row = owned(self.s, ProfileRow)
        if row is not None:
            self.s.delete(row)
            self._held.pop(ProfileRow, None)
        answers = persona.load(self.s)
        if answers is not None and answers.families:
            persona.save(self.s, answers.model_copy(update={"families": []}), self.now)
        self.s.flush()

    def _saved_cv(self) -> MasterCV | None:
        """The newest saved CV as stored, or None before the first. Read from its row, not the cache:
        a caller may have edited the cached CV in place and be saving that very object."""
        row = self.s.scalars(select(MasterCvRow).order_by(MasterCvRow.version.desc()).limit(1)).first()
        return MasterCV.model_validate(row.data) if row is not None else None

    def _carry_upskills_notes(self, previous: int, version: int) -> None:
        """6 Dec (M22): an edit keeps the Upskills analyst's notes and summary (UPSK-08). Both are kept
        per CV version, so the version an edit saved had none until the next search labelled every
        term again — merges and traits undone, and paid for twice. Not on an import (`replace`): a
        new CV's gaps are another person's, as far as the notes know."""
        from .upskills_analyst import SUMMARY_KEY

        for note in self.s.scalars(select(SkillNoteRow).where(SkillNoteRow.cv_version == previous)).all():
            self.s.merge(
                SkillNoteRow(
                    term=note.term,
                    cv_version=version,
                    kind=note.kind,
                    same_as=note.same_as,
                    evidence=note.evidence,
                    family_note=note.family_note,
                    model=note.model,
                    created_at=note.created_at,
                )
            )
        summary = get_kv(self.s, f"{SUMMARY_KEY}{previous}")
        if summary:
            # Its `version` names the report it read, so the next search sees the report moved and
            # writes a new one; until then the page shows this one rather than none.
            set_kv(self.s, f"{SUMMARY_KEY}{version}", summary)

    def _has_measured_packs(self) -> bool:
        """Whether any drafted pack has an ATS report `remeasure_ats` would measure again."""
        stmt = (
            select(func.count())
            .select_from(ApplicationRow)
            .join(DocumentRow, DocumentRow.application_id == ApplicationRow.id)
            .where(DocumentRow.kind == "ats", ApplicationRow.status.notin_(("drafting", "discarded")))
        )
        return bool(self.s.scalar(stmt))

    def mark_cv_import(self, version: int, *, dry_run: bool = False) -> str:
        """3 Dec: stamp `CV_IMPORTED_KEY` at CV `version`'s save time, for a CV imported before
        `put_cv` stamped imports itself (nothing records whether a version was an import or an
        edit, so the person names it). Returns the stamp; `dry_run` only returns it."""
        row = owned(self.s, MasterCvRow, version)
        if row is None:
            raise ApiError(404, "NOT_FOUND", f"This account has no CV version {version}.")
        if not dry_run:
            set_kv(self.s, CV_IMPORTED_KEY, row.saved_at)
        return row.saved_at

    def import_cv_yaml(self, text: str) -> MasterCV:
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as err:
            first = str(err).split("\n")[0] or "syntax error"
            raise ApiError(422, "BAD_YAML", f"That YAML doesn't parse: {first}") from None
        try:
            cv = MasterCV.model_validate(data)
        except ValidationError as err:
            raise validation_error(list(err.errors())) from None
        cv.version = self.cv().version  # proposed only; saving increments it (CV-03)
        return cv

    # How much of an uploaded document is sent to a model. A CV is one or two pages; anything
    # past this is a portfolio, a publication list or a PDF that extracted badly, and paying to
    # read 60,000 characters of it helps nobody. Truncating is better than refusing: the person
    # gets their roles and skills and fixes the tail by hand.
    CV_TEXT_LIMIT = 24_000

    def parse_cv_text(self, text: str) -> CvProposal:
        """CV-03: an uploaded CV's text, read into the contract. Saves nothing.

        20 Dec: the model (`cv.parse`) reads it, every time; `domain.cv_extract` only when the model
        can't, marked `read_by="rules"` so the person checks every line. The ids come from
        `domain.cv_build`, never from the model — see that module for why.

        6 Dec: with the contact details the CV's header gives, read in code from the raw text
        (`cv_extract.contacts`). They never reach a model: the model gets the scrubbed text. The person
        chooses whether to keep them.
        """
        body = text.strip()
        if not body:
            raise ApiError(
                422, "VALIDATION", "That file had no readable text in it. If it's a scan, the text has to be typed in."
            )
        if len(body) < 120:
            raise ApiError(
                422,
                "VALIDATION",
                "That file had almost no text in it — it's probably a scanned image rather than a text PDF. "
                "Export it from your word processor, or paste the text instead.",
            )
        clipped = body[: self.CV_TEXT_LIMIT]
        # 20 Dec (the user's ruling, "Model FIRST"): the model reads every upload. The rule-based reader
        # (`domain.cv_extract`) read a finance CV confidently and wrong in eight places — no two CVs are
        # laid out alike. It now reads only when the model can't, and says so (`read_by`).
        # PRIV-01 for this task is `scrub_contacts`, not the stored-contact redactor — see
        # `pii.scrub_contacts` for why the usual one is the wrong instrument on an upload.
        read_by: Literal["model", "rules"] = "model"
        try:
            document = untrusted("uploaded CV", scrub_contacts(clipped))
            parsed = structured(self.s, "cv.parse", ParsedCv, {"document": document}, redact=False)
        except ApiError as exc:
            fallback = cv_extract.extract(clipped).cv
            if fallback is None:
                raise
            logfire.warn("cv.parse read by rules: the model failed with {code}", code=exc.code)
            parsed, read_by = fallback, "rules"
        # A new account has no CV yet: its first one is read here, in onboarding (19 Dec).
        cv = cv_build.to_master_cv(parsed, version=self._cv_version_or_zero())
        if not cv.experience and not cv.projects and not cv.education:
            raise ApiError(
                422,
                "VALIDATION",
                "WERA couldn't find any roles, projects or education in that file. Check it's the right document, "
                "or import a WERA YAML file instead.",
            )
        email, phone, location = cv_extract.contacts(clipped)
        found = email or phone or location
        return CvProposal(
            cv=cv, contact=ContactProposal(email=email, phone=phone, location=location) if found else None, read_by=read_by
        )

    def get_contact(self) -> Contact:
        return state.contact(self.s)

    def put_contact(self, contact: Contact) -> Contact:
        row = owned(self.s, ContactRow)
        if row is None:  # same reasoning as `_profile_row`
            raise ApiError(500, "NOT_SEEDED", "This database has no contact row. Run `wera reset` to rebuild it.")
        row.email, row.phone, row.address = contact.email, contact.phone, contact.address
        return contact

    def get_profile(self) -> SearchProfile:
        return self._profile()

    # The profile fields that say where a job may be (SRCH-11). Changing any of them re-applies
    # MATCH-01's location rule to the jobs already found (`refilter_where`).
    WHERE_FIELDS = ("countries", "locations", "city_scope", "remote")
    # 9 Dec (M34): the other profile fields the filters read, for the corpus matcher's watermark.
    RULE_FIELDS = ("exclude", "seniority", "recency")

    def _corpus_mode(self) -> bool:
        """Whether this account's watchlist is matched from the corpus (M34, `matcher.mode`)."""
        from ..match.run import CORPUS, mode_for

        return mode_for(self.s) == CORPUS

    def put_profile(self, profile: SearchProfile) -> SearchProfile:
        """Save the profile. When "where" changed, the jobs already found follow it at once
        (`refilter_where`), and `where_change` says how many moved."""
        before = self._profile_or_none()
        # SRCH-11 (17 Nov): a country outside the markets WERA searches for now can stay where it
        # was saved, but can't be added — no search would go there.
        from ..domain.places import country_name, market_countries

        previous_countries = before.countries if before is not None else []
        added = [c for c in profile.countries if c not in previous_countries and c not in market_countries()]
        if added:
            names = ", ".join(country_name(c) for c in added)
            raise ApiError(
                422,
                "VALIDATION",
                f"WERA searches Europe and North America for now; {names} can't be added.",
                {"countries": f"{names} isn't searched for now: WERA covers Europe, the US and Canada."},
            )
        profile.updated_at = iso(self.now)
        moved = before is not None and any(getattr(before, f) != getattr(profile, f) for f in self.WHERE_FIELDS)
        if before is not None and self._corpus_mode():
            # 9 Dec (M34): matched from the corpus, a change of titles re-matches it at once as a change
            # of places does (`refilter_where`) — postings the old titles passed over may suit the new
            # ones — and a change to another rule the filters read forgets the watermark, so the next
            # pass matches the whole corpus again.
            moved = moved or before.titles != profile.titles
            if any(getattr(before, f) != getattr(profile, f) for f in self.RULE_FIELDS):
                from ..match.run import reset_watermark

                reset_watermark(self.s)
        # The jobs first, the profile row last (M27): its UPDATE locks the row until the commit, and
        # with the re-filter after it a slow save held that lock for 76 s while three more queued.
        self.where_change = self.refilter_where(profile) if moved else None
        row = owned(self.s, ProfileRow)
        if row is None:
            # The first save for an account: its one profile row is created here (onboarding, 30 Nov).
            self.s.add(ProfileRow(data=profile.model_dump(mode="json")))
        else:
            row.data = profile.model_dump(mode="json")
        return profile

    def refilter_where(self, profile: SearchProfile | None = None) -> WhereChange:
        """MATCH-01's location rule again, over the jobs already found, after "where" changed.

        Before this, a job was judged on where it is once, when it arrived: change the profile
        from London to Switzerland and the London jobs stayed on the list while every Swiss job
        already found stayed hidden. Now both directions, at once and for free:

        * a hidden job the filters would keep today comes back unscored (`refilter_hidden`, with
          the same checks), joining the backlog "Find more" scores first;
        * a job on the list that is now somewhere the person isn't looking is hidden, with the
          reason. Only for where it is: a where change is not a reason to re-judge a title. And
          never a job the person brought back from hiding themselves, which stays where they put it.

        Only `new` jobs are touched in either direction — a decision a person made stays made.

        9 Dec (M34): matched from the corpus, the hidden jobs aren't all saved any more, so re-filtering
        what is saved can't bring back a posting that is now in the person's places: the corpus is
        matched again instead (`match.run.rematch`), and only the hidden jobs no posting stands behind
        (a board search's, an alert's) are re-filtered as before.
        """
        profile = profile or self._profile()
        if self._corpus_mode():
            from ..match.run import rematch

            shown = rematch(self, profile) + len(self.refilter_hidden(apply=True, profile=profile, unmatched=True))
        else:
            shown = len(self.refilter_hidden(apply=True, profile=profile))
        unhidden = set(self.s.scalars(select(DecisionRow.job_id).where(DecisionRow.decision == "unhide")).all())
        hidden = 0
        rows = [row for row in self.s.scalars(select(JobRow).where(JobRow.status == "new")).all() if row.id not in unhidden]
        filters.warm([row.title for row in rows], profile)
        for row in rows:
            job = self._job(row)
            reason = filters.hidden_reason(job, profile, self.now)
            if reason and reason.startswith((filters.ELSEWHERE, filters.UNPLACED)):
                job.status, job.hidden_reason = "hidden", reason
                save_job(self.s, job)
                hidden += 1
        self.s.flush()
        logfire.info("Where changed: {shown} job(s) back, {hidden} hidden", shown=shown, hidden=hidden)
        return WhereChange(shown=shown, hidden=hidden)

    def strategy(self, *, refusing: set[str] | None = None) -> TargetMatrix | None:
        """The Strategist's matrix, while it still answers the current question.

        Read-only and free: a stale matrix (new CV, new profile, new scoring model) is reported as
        none rather than used, so a board search never runs on a plan for somebody else's search.
        Nothing here calls a model; `refresh_strategy` does.
        """
        cached = get_kv(self.s, "target_matrix")
        if not cached:
            return None
        matrix = TargetMatrix.model_validate(cached)
        current = strategist.is_current(matrix, cv_version=self.cv().version, profile=self._profile(), model=self.scoring_model())
        if not current:
            return None
        # The queries are rebuilt on every read — in code, for free — and kept when they change, so
        # `GET /strategy` always shows what a search would send. Kept as they were made, they went
        # stale the moment anything they're built from moved without making the plan stale: a board
        # approved, or how queries are written (measured: a level word added, and a current plan
        # went on sending the old searches).
        fresh = strategist.queries(self._profile(), self.cv_profile_cached(), sites(), matrix)
        fresh = strategist.leave_out(fresh, self.refusing_hosts(probe=False) if refusing is None else refusing)
        if fresh != matrix.queries:
            matrix.queries = fresh
            set_kv(self.s, "target_matrix", matrix.model_dump(mode="json"))
        return matrix

    def refusing_hosts(self, *, probe: bool) -> set[str]:
        """SRCH-30: the hosts this search would query or meet whose robots.txt refuses WERA.

        `probe=False` answers from the week's cached verdicts and never touches the network, for
        reads; `probe=True` asks any host not checked this week, before a search. Demo mode asks
        nothing (DEMO-02). Nor does a stopped Redis: there is nowhere to keep the answers, and the
        search stops on `REDIS_DOWN` straight after, so asking would fetch seven files for nothing.
        """
        if get_settings().wera_demo_mode:
            return set()
        from ..sources import robots, targets

        try:
            client = targets.connect()
        except ApiError:
            return set()
        probes = strategist.robots_probes(self._profile(), sites(), wera().unreadable_hint)
        return robots.refusing_hosts(probes, redis=client, probe=probe)

    def search_queries(
        self, *, refresh: bool = True, probe: bool | None = None
    ) -> tuple[list[PlannedQuery], TargetMatrix | None]:
        """SRCH-20, stage 1: the queries for the current CV and profile, and the plan they came from.

        A stale plan is replaced first when `refresh` allows (one `strategist.plan` call). If that
        can't be had — budget, provider, no countries — the queries are still built from the CV
        and the profile, just without the Strategist's localised terms: a search that can't plan
        should search in the person's own words rather than not at all.

        Hosts whose robots.txt refuses WERA are left out (SRCH-30), asked afresh when `probe` —
        by default, when `refresh` is, which is to say before a search rather than for a read.
        """
        refusing = self.refusing_hosts(probe=refresh if probe is None else probe)
        matrix = self.strategy(refusing=refusing)
        if matrix is None and refresh and not self.plan_recently_failed():
            try:
                matrix = self.refresh_strategy()
            except ApiError as exc:
                set_kv(self.s, PLAN_FAILED_KEY, {"key": self._plan_attempt_key(), "at": iso(self.now), "code": exc.code})
                logfire.warn("Searching without a fresh Strategist plan: {code}", code=exc.code)
            else:
                if get_kv(self.s, PLAN_FAILED_KEY):
                    set_kv(self.s, PLAN_FAILED_KEY, {})
        planned = (
            matrix.queries if matrix is not None else strategist.queries(self._profile(), self.cv_profile_cached(), sites(), None)
        )
        kept = self._without_learned_excludes(strategist.leave_out(planned, refusing))
        if refusing:
            dropped = sorted(
                {q.domain or "" for q in planned if q.source == "board"} - {q.domain or "" for q in kept if q.source == "board"}
            )
            logfire.info(
                "Leaving out {count} host(s) whose robots.txt refuses WERA: {hosts}",
                count=len(refusing),
                hosts=sorted(refusing),
                boards_dropped=dropped,
                queries_dropped=len(planned) - len(kept),
            )
        return kept, matrix

    def _without_learned_excludes(self, planned: list[PlannedQuery]) -> list[PlannedQuery]:
        """PRF-06: an exclusion the person accepted from learning also narrows the searches, so
        Serper isn't paid for postings the profile would hide. `-intitle:`, not a bare `-word`:
        a post that mentions security in its body is not a security job. Only learned terms — the
        profile's seniority exclusions ("Senior", "Lead") stay the filter's job, since a junior
        post routinely says who it reports to."""
        terms = [t for t in get_kv(self.s, learning.LEARNED_EXCLUDES_KEY) or [] if t in self._profile().exclude]
        if not terms:
            return planned
        minus = " ".join(f'-intitle:"{t}"' for t in terms)
        return [q.model_copy(update={"q": f"{q.q} {minus}"}) for q in planned]

    def plan_seconds(self) -> float:
        """How long a Strategist plan usually takes: the median of the last five that answered, for
        the planning step's bar to move by (UX-01). Fifteen seconds before there are any."""
        latencies = sorted(
            self.s.scalars(
                select(LlmCallRow.latency_ms)
                .where(LlmCallRow.task == "strategist.plan", LlmCallRow.ok.is_(True))
                .order_by(LlmCallRow.id.desc())
                .limit(5)
            ).all()
        )
        return latencies[len(latencies) // 2] / 1000 if latencies else 15.0

    def _plan_attempt_key(self) -> str:
        return f"{self.plan_key()}:{self.scoring_model()}"

    def plan_recently_failed(self) -> bool:
        """Whether the Strategist failed this same plan in the last `PLAN_RETRY_MS`.

        A failed plan used to be asked for again by every search, and paid for again: on 16–17 Nov
        each one cost 37–115 seconds and two cut-off replies before the search fell back to the
        person's own titles anyway. A new CV, profile or model is a new plan, and is asked.
        """
        failed = get_kv(self.s, PLAN_FAILED_KEY)
        if not isinstance(failed, dict) or failed.get("key") != self._plan_attempt_key():
            return False
        try:
            return self.now - parse_ms(failed["at"]) < PLAN_RETRY_MS
        except (KeyError, TypeError, ValueError):
            return False

    def cv_fingerprint(self) -> str:
        """What the scorer reads of the current CV (`fit.scoring_fingerprint`): a score's CV key."""
        from ..nodes.fit import scoring_fingerprint

        return scoring_fingerprint(self.cv())

    def pool_key(self) -> str:
        """The shared pool a search's public postings wait in: the industry and the level (18 Nov).

        The industry is the Strategist's `field` ("backend engineering"), else the titles when
        there is no plan. The pool holds postings only — url, title, snippet, source, country —
        nothing about the person, ranked against each reader's own CV when they read it. So a
        second search in a day, or later a second person in the same industry, starts from a
        filled pool and pays only for what is new.
        """
        profile = self._profile()
        matrix = get_kv(self.s, "target_matrix") or {}
        field = re.sub(r"[^a-z0-9]+", "-", str(matrix.get("field") or "").lower()).strip("-")
        industry = field or f"titles-{strategist.pool_key(profile)}"
        return f"{industry}:{'+'.join(sorted(profile.seniority)) or 'any'}"

    def reader_key(self) -> str:
        """This person's record of what they have read from a pool (`TargetQueue(reader=…)`)."""
        return f"me-{strategist.pool_key(self._profile())}"

    def plan_key(self) -> str:
        """Which plan a discovery queue belongs to: the CV version and the profile's fingerprint."""
        from ..sources.targets import plan_key

        return plan_key(self.cv().version, strategist.profile_key(self._profile()))

    def refresh_strategy(self) -> TargetMatrix:
        """Run the Strategist, queue the boards it proposes, and keep the matrix.

        Proposals are appended to `sites.yaml` unreviewed — the same append-only queue discovery
        writes to, under the same `max_sites` ceiling — after their domain has answered over the
        network. The matrix records which ones made it.
        """
        from ..config import sites_file, write_sites

        cv, profile = self.cv(), self._profile()
        matrix, proposals = strategist.plan(
            self.s,
            cv=cv,
            cv_profile=self.cv_profile(),
            profile=profile,
            sites=sites(),
            model=self.scoring_model(),
            now=self.now,
        )
        file = sites_file()
        live = [s for s in file.sites if s.declined_on is None]
        room = max(0, file.max_sites - len(live))
        found = strategist.verified_proposals(proposals[:room], field=matrix.field, today=_local(self.now).date()) if room else []
        if found:
            write_sites(file.model_copy(update={"sites": [*file.sites, *found]}))
            logfire.info("Strategist proposes {count} board(s) for review", count=len(found))
        for market in matrix.markets:
            market.proposed = [s.domain for s in found if market.country in s.countries]
        set_kv(self.s, "target_matrix", matrix.model_dump(mode="json"))
        return matrix

    def cv_profile_cached(self) -> CvProfile:
        """The rubric without asking a model: the computed half, plus the model half if it is
        already cached for this CV. For reads that must stay free (`strategy`)."""
        cv = self.cv()
        cached = get_kv(self.s, "cv_profile")
        judged = None
        if cached and cached.get("cvVersion") == cv.version:
            judged = CvProfileOutput.model_validate(cached["judged"], context={"cv": cv})
        return build_profile(cv, judged)

    def cv_profile(self) -> CvProfile:
        """The candidate rubric for the current CV (`domain.cv_profile`).

        The computed half is rebuilt on every call — it is cheap and always matches the CV. The
        model half is paid for once per CV version and cached, because the CV only changes when
        the person saves it. A failed call is not cached, so the next read tries again; until
        then the profile says `judged: false` rather than showing empty fields as answers.
        """
        cv = self.cv()
        cached = get_kv(self.s, "cv_profile")
        judged: CvProfileOutput | None = None
        if cached and cached.get("cvVersion") == cv.version:
            judged = CvProfileOutput.model_validate(cached["judged"], context={"cv": cv})
        else:
            try:
                judged = structured(self.s, "cv.profile", CvProfileOutput, {"cv": cv_text(cv)}, context={"cv": cv})
            except ApiError as exc:
                logfire.warn("Couldn't profile CV v{version}: {code}", version=cv.version, code=exc.code)
            else:
                set_kv(self.s, "cv_profile", {"cvVersion": cv.version, "judged": judged.model_dump(mode="json")})
        return build_profile(cv, judged)

    def generate_profile(self) -> ProfileProposalResult:
        """PRF-01/PRF-04: propose a profile from the master CV and show what would change.

        Saves nothing — the person reviews the diff field by field and then PUTs what they want.

        PRF-07 (1 Dec): the Job Type QA's answers, when saved, lean it. The family and level go to
        the model as context for the titles; seniority, work mode, countries and deal-breakers are
        applied in code (`persona.apply`), because they are the person's word, not a guess.
        """
        from . import persona

        cv = self.cv()
        saved = self._profile_or_none()
        # A new account has no profile until onboarding saves this proposal (1 Dec): it used to
        # answer NOT_SEEDED here, so "Build my profile" could never work for anyone but `local`.
        current = saved if saved is not None else self._starting_profile()
        prefs = persona.load(self.s)
        proposal = structured(
            self.s,
            "profile.generate",
            ProfileProposal,
            {
                "cv": cv_text(cv),
                "current": profile_text(saved) if saved is not None else "none",
                "persona": persona.prompt_text(prefs),
            },
            context={"cv": cv},
        )
        # The model is told to use the CV's spellings and the schema enforces it; this keeps the
        # order and casing the CV uses, so a proposal never renames a skill.
        by_name = {s.name.casefold(): s.name for s in cv.skills}
        skills = [by_name.get(s.casefold(), s) for s in proposal.skills]
        # Where, how remote and how recent are the person's, like the boards: a CV says what
        # someone can do, not where they want to do it. Proposing them meant every regenerate
        # defaulted to "Use new" on a location the model guessed from the CV's address line (14
        # Nov), so the place someone had picked was replaced by the one they lived in. The CV's
        # place is offered only to a profile that names nowhere at all — and the QA's countries
        # name somewhere (1 Dec), so the CV's city isn't offered against the country they chose.
        anywhere = not current.locations and not current.countries and not (prefs and prefs.countries)
        proposed = SearchProfile(
            titles=proposal.titles,
            skills=skills,
            locations=proposal.locations[:8] if anywhere else current.locations,
            remote=current.remote,
            seniority=proposal.seniority,
            exclude=proposal.exclude,
            # The person's own choices, not the model's: which boards, which countries, which
            # channels. `countries` has to be carried explicitly — it was omitted when SRCH-11
            # added it, and because the field defaults to `[]` the proposal silently emptied it:
            # the diff showed nothing (it isn't a proposed field), and accepting the proposal
            # made SRCH-11 fail open to every reviewed board. A default that means "anywhere" is
            # exactly the wrong thing to arrive at by accident.
            sites=current.sites,
            countries=current.countries,
            recency=current.recency,
            channels=current.channels,
            generated_from_cv_version=cv.version,
            updated_at=iso(self.now),
        )
        proposed = persona.apply(proposed, prefs)
        # 6 Dec (M22): skills new to the profile first, then the rest in the proposal's order. The
        # searches pair the titles with the profile's first skills (`strategist._query_skills`), so
        # a skill just added to the CV is searched for once the person accepts it, not cut off last.
        proposed.skills = new_first(current.skills, proposed.skills)
        diff = profile_diff(current, proposed)
        # Where and how remote are carried, so `profile_diff` never lists them; when the answers
        # move them, the diff says so, or a regenerate would change them silently (PRF-04).
        if saved is not None and proposed.countries != current.countries:
            change = diff_lists(current.countries, proposed.countries)
            if change["added"] or change["removed"]:
                diff["countries"] = change
        if saved is not None and proposed.remote != current.remote:
            diff["remote"] = {"from": current.remote, "to": proposed.remote}
        return ProfileProposalResult(proposed=proposed, diff=diff, cv_version=cv.version)

    def _starting_profile(self) -> SearchProfile:
        """What a new account's first proposal is compared with and carries (onboarding, 1 Dec).

        Never saved or validated as it stands: it has no titles. Every reviewed board, any work
        mode, three weeks' recency, and board search and the watchlist on; the alert inbox is off,
        because the mailbox is the install's and not a new account's.
        """
        return SearchProfile.model_construct(
            titles=[],
            skills=[],
            locations=[],
            countries=[],
            city_scope="first",
            remote="any",
            seniority=[],
            exclude=[],
            sites=[s.domain for s in sites() if s.reviewed],
            recency="21d",
            channels=ProfileChannels(board_search=True, inbox=False, watchlist=True),
            generated_from_cv_version=0,
            updated_at=iso(self.now),
        )

    # ---- Settings (SET-01…07) ----

    def get_settings(self) -> SettingsResponse:
        self.settle()
        from ..api.scheduler import next_search_at

        env = get_settings()
        data = self._settings()
        schedule = {"enabled": False, "cron": DEFAULT_SEARCH_CRON, **(data.get("searchSchedule") or {})}
        return SettingsResponse.model_validate(
            {
                **data,
                "searchSchedule": {
                    **schedule,
                    "nextRunAt": None if env.wera_demo_mode else next_search_at(schedule),
                    "creditsThisWeek": self.credits_this_week(),
                    "weeklyCreditCap": self.firecrawl_week_cap(),  # 15 Dec (M47): the plan's
                    **_google_left(env.wera_demo_mode),
                },
                # SET-06: the real figure, from the rows the gateway writes (not a stored number).
                "spentThisWeekUsd": spent_this_week_usd(self.s, self.now),
                "demoMode": env.wera_demo_mode,
                "secrets": SecretsStatus.model_validate(env.secret_status()).model_dump(),
                "llmProvider": llm_provider_name(data["baseUrl"]),
                "allowClearJobs": wera().allow_clear_jobs,
                "maxScoredPerDay": self.plan_limits().scores_per_day,  # 15 Dec (M47): the plan's
                "scheduledIntake": bool(data.get("scheduledIntake", False)),
                "learnedRanking": data.get("learnedRanking") is not False,
                "dailyScoreLimit": self.daily_score_limit(),
                "showPreviewsOutsidePlaces": self.previews_outside_places(),
                "inbox": {**data["inbox"], "address": self._inbox_address()},
            }
        )

    def _inbox_address(self) -> str | None:
        """15 Dec (M44): this account's alerts address (`inbox_routing`), its tag made on first asking.
        None without a mailbox, or when the mailbox is the `local` account's alone."""
        from . import inbox_routing

        if not inbox_routing.has_mailbox() or inbox_routing.single_mailbox():
            return None
        return inbox_routing.address_for(inbox_routing.tag_for(self.s))

    def put_settings(self, patch: SettingsPatch) -> SettingsResponse:
        data = dict(self._settings())
        changes = patch.model_dump(mode="json", exclude={"inbox"})
        # SET-01: a tier the person picked here is theirs and config must stop overriding it; a
        # tier they never touched should keep tracking `config/wera.yaml`. Recorded per tier
        # rather than as one flag, so choosing a writing model doesn't silently freeze the other
        # three at whatever they happened to be that day. See `state.with_model_defaults`.
        if "models" in changes:
            before = data.get("models") or {}
            picked = {tier for tier, model in (changes["models"] or {}).items() if model != before.get(tier)}
            data[state.MODELS_CHOSEN] = sorted(set(data.get(state.MODELS_CHOSEN) or []) | picked)
        data.update(changes)
        if patch.inbox is not None:
            data["inbox"] = {**data["inbox"], "senders": patch.inbox.senders}
        self._save_settings(data)
        self.s.flush()
        if patch.scheduled_intake is not None:
            enabled = patch.scheduled_intake

            async def apply_intake() -> None:
                from ..api import scheduler

                scheduler.apply_intake_schedule(enabled)

            self.defer(apply_intake, name="scheduled-intake:apply")
        if patch.search_schedule is not None:
            # Applied once the save has committed, so the running schedule never gets ahead of
            # the stored one — a save that failed would otherwise leave a search scheduled that
            # the Settings screen says is off.
            schedule = patch.search_schedule.model_dump(mode="json", by_alias=True)

            async def reschedule() -> None:
                from ..api import scheduler

                scheduler.apply_search_schedule(schedule)

            self.defer(reschedule, name="scheduled-search:apply")
        return self.get_settings()

    def test_provider(self, provider: str) -> TestResult:
        if provider not in ("llm", "firecrawl", "inbox"):
            raise ApiError(404, "NOT_FOUND", "Unknown provider.")
        env = get_settings()
        if env.secret_status()[provider] != "set":
            name = {"llm": "LLM_API_KEY", "firecrawl": "FIRECRAWL_API_KEY", "inbox": "ALERTS_IMAP_APP_PASSWORD"}[provider]
            return TestResult(ok=False, code=f"{provider.upper()}_KEY_MISSING", message=f"{name} isn't set on the server.")
        if env.wera_demo_mode:
            # DEMO-02: demo mode makes no outbound calls, so a live check can't run.
            return TestResult(
                ok=False, code="DEMO_MODE", message="The key is set. Demo mode makes no outbound calls, so it wasn't tested."
            )
        result = providers.check(provider, env)
        if result.ok and provider == "llm":
            self._save_settings({**self._settings(), "llmLastCheckedAt": iso(self.now)})
        return result


# ---------------------------------------------------------------------------


def _cv_file_error(issues: list[CvIssue]) -> ApiError:
    """422 with each issue keyed by where it is, the way a form's fields are (SPEC §9.4)."""
    fields = {(f"line {i.line}" if i.line else i.where or "file"): i.message for i in issues}
    first = issues[0] if issues else CvIssue(message="The CV file isn't valid.")
    return ApiError(422, "CV_FILE_INVALID", (f"Line {first.line}: " if first.line else "") + first.message, fields)


def _first_line(err: Exception) -> str:
    return (str(err).strip().splitlines() or [type(err).__name__])[0][:300]


def _unmeasured(ats: AtsReport) -> str | None:
    """3 Dec: why a report's coverage is no measurement — the keywords part's own reason — when the
    post named no keywords to count. Its 0 would read as "none of them", and there were none."""
    if ats.keywords:
        return None
    part = next((p for p in ats.parts if p.id == "keywords"), None)
    return part.detail if part else "Not measured: the post names no keywords."


def _split_doc_id(doc_id: str) -> tuple[str, str]:
    i = doc_id.rfind(".")
    if i < 0:
        raise ApiError(404, "NOT_FOUND", "Unknown document.")
    return doc_id[:i], doc_id[i + 1 :]


def _remove_bullet(doc: TailoredCV, bullet_id: str) -> None:
    for section in doc.sections:
        for item in section.items:
            idx = next((i for i, b in enumerate(item.bullets) if b.source_ids and b.source_ids[0] == bullet_id), -1)
            if idx >= 0:
                item.bullets.pop(idx)
                doc.omitted_bullet_ids.append(bullet_id)
        section.items = [it for it in section.items if it.bullets]
    doc.sections = [s for s in doc.sections if s.items]


def _parse_ats_url(host: str, path: str) -> dict[str, str] | None:
    parts = [p for p in path.split("/") if p]
    if host.endswith("greenhouse.io") and len(parts) >= 3 and parts[1] == "jobs":
        return {"vendor": "greenhouse", "boardToken": parts[0], "jobId": parts[2]}
    if host == "jobs.lever.co" and len(parts) >= 2:
        return {"vendor": "lever", "boardToken": parts[0], "jobId": parts[1]}
    if host == "jobs.ashbyhq.com" and len(parts) >= 2:
        return {"vendor": "ashby", "boardToken": parts[0], "jobId": parts[1]}
    return None


def _quick_evidence(cv: MasterCV, text: str, quote: str) -> FitEvidence:
    """Phase 1 quick match (§8.1) for pasted jobs: keyword coverage against the CV, scored in code."""
    vocab = [*(s.name for s in cv.skills), "LLMs", "Agents", "Docker", "Kubernetes", "AWS", "RAG", "Model evaluation"]
    terms = list(dict.fromkeys(t for t in vocab if text_has_term(text, t)))
    master = master_cv_text(cv)
    backed = [t for t in terms if text_has_term(master, t)]
    coverage = len(backed) / len(terms) if terms else 0.3
    ids = [
        b.id
        for r in [*cv.experience, *cv.projects]
        for b in r.bullets
        if any(text_has_term(f"{b.text} {' '.join(b.tags)}", t) for t in backed)
    ][:2]
    core = js_round(10 * coverage * 10) / 10
    empty = {"jobQuote": "", "cvBulletIds": []}
    return FitEvidence.model_validate(
        {
            "core": SubScore(score=core, job_quote=quote, cv_bullet_ids=ids).model_dump(),
            "adjacent": {"score": max(4, core - 1), **empty},
            "experience": {"score": 6, **empty},
            "eligibility": {"score": 7, **empty},
            "reason": f"{len(backed)} of {len(terms)} key terms are backed by your CV.",
            "jobQuote": quote,
            "cvBulletIds": ids,
            "keywords": [{"term": t, "weight": "required" if i < 5 else "nice"} for i, t in enumerate(terms)],
            "model": "qwen/qwen3.7-flash",
        }
    )

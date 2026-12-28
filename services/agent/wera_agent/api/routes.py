"""HTTP routes (SPEC §9.1). The web app's route handlers forward to these one to one; the
browser never calls this service directly."""

from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse

from ..analytics_events import capture
from ..db import state
from ..db.session import transaction
from ..email import links as email_links
from ..errors import ApiError, FullAdNeeded, error_body
from ..graphs.application import advance
from ..graphs.intake import run_intake, run_rescore
from ..llm.gateway import flush_unrecorded
from ..schemas.account import AccountDeleteIn, AccountErased
from ..schemas.api import (
    ApplicationList,
    ApplicationPatchIn,
    CvFileSaved,
    CvImportIn,
    CvParseIn,
    CvVersion,
    DecisionIn,
    DescriptionIn,
    DocumentPatchIn,
    EmailOffIn,
    ImportTextIn,
    ImportUrlIn,
    JobList,
    JobsCleared,
    JobTranslationOut,
    NavCounts,
    PlaceOption,
    PreviewRead,
    PreviewsReadIn,
    ProfileProposalResult,
    RegenerateIn,
    RunIn,
    ShortlistHead,
    ShortlistMeta,
    SiteOption,
    SiteReviewIn,
    Started,
    TestResult,
)
from ..schemas.applications import ApplicationWithJob
from ..schemas.cv import (
    Contact,
    CvLine,
    CvProposal,
    ImproveIn,
    ImproveKeywords,
    ImproveProposal,
    MasterCV,
    UpgradeIn,
    UpgradeProposal,
)
from ..schemas.cv_file import CvFile, CvFileIn, CvPreview
from ..schemas.cv_insights import CvInsights, MasterCvPreview
from ..schemas.cv_profile import CvProfile
from ..schemas.cv_strength import CvReview, CvStrength
from ..schemas.jobs import Job, ScoredJob
from ..schemas.learning import SuggestionList
from ..schemas.letter import MasterLetter, MasterLetterIn, MasterLetterParseIn
from ..schemas.pack import AtsCompare, AtsReport, WritingReport
from ..schemas.persona import FamilySuggestion, JobPreferences, PersonaOptions
from ..schemas.plans import PlanUsage
from ..schemas.profile import SavedProfile, SearchProfile
from ..schemas.runs import Estimate, IntakeRun, RunIds
from ..schemas.settings import SettingsPatch, SettingsResponse
from ..schemas.strategy import TargetMatrix
from ..schemas.upskills import (
    UpskillsAiSummary,
    UpskillsAiSummaryState,
    UpskillsLine,
    UpskillsLineIn,
    UpskillsReport,
    UpskillsVersion,
)
from ..services.accounts import ensure_account
from ..services.admin import audit as admin_audit
from ..services.store import Store, brief_job

# Aliased: this module already has a `get_settings` *route*, which would shadow it.
from ..settings import get_settings as environment
from ..tasks import spawn
from .admin import Admin

router = APIRouter()

CHANNELS = ["board_search", "email_alert", "watchlist"]
# What `GET /jobs` can rank. `hidden` is deliberately absent: MATCH-01 hides a job before any
# model call, so it has no fit report and no place in a list sorted by score. Hidden jobs are
# served by `GET /jobs/meta`, with their reason, which is what the Jobs screen reads.
STATUSES = ["new", "shortlisted", "in_application", "snoozed", "rejected", "closed", "archived"]


def store(request: Request) -> Iterator[Store]:
    deferred: list[tuple[Any, str]] = []
    try:
        account = request.state.account
        # The account's row is created in its own transaction, so a request that then fails (a
        # missing CV, say) cannot roll the new account back with it (M2).
        with transaction(account) as session:
            ensure_account(
                session,
                account,
                email=getattr(request.state, "email", None),
                email_verified=getattr(request.state, "email_verified", False),
            )
        # The session is the request's account's (set by the middleware, `main.create_app`).
        with transaction(account) as session:
            s = Store(session)
            deferred = s.deferred
            yield s
    finally:
        # Runs even when the request failed, because a model call that failed still cost money
        # and its row was rolled back with the rest of the work (see gateway._record).
        flush_unrecorded()
    # Committed by now, so background work sees the decision it is acting on and doesn't
    # contend with this request for the write lock (see wera_agent/tasks.py).
    for make, name in deferred:
        spawn(make(), name=name)


# `scope="function"`: the transaction commits **before** the response is sent. FastAPI's default
# for a dependency with `yield` is the other way round — the response goes out and the commit
# follows — so a screen that refreshed on the 200 could read the state from before its own
# change (seen live: "Clear jobs" answered, and a read straight after still counted every job).
S = Annotated[Store, Depends(store, scope="function")]


# ---- shell ----


@router.get("/nav")
def nav(s: S) -> NavCounts:
    return s.nav_counts()


@router.get("/sites")
def list_sites(s: S) -> list[SiteOption]:
    return s.sites()


@router.get("/places")
def list_places(s: S) -> list[PlaceOption]:
    """SRCH-11: the countries the profile can target, with what searches each. Free."""
    return s.places()


@router.post("/sites/{domain}/review")
def review_site(s: S, domain: str, body: SiteReviewIn) -> list[SiteOption]:
    """SRCH-04/12: record that a person decided about a board WERA proposed.

    A `POST .../review` rather than a `PATCH` on the site, following `POST /jobs/{id}/decision`:
    this is a decision with a meaning attached — "I have read this site's terms and robots.txt" —
    not a generic config edit that happens to be reachable over HTTP.
    """
    return s.review_site(domain, approve=body.action == "approve")


# ---- jobs and Gate 1 ----


@router.get("/jobs")
def list_jobs(
    s: S,
    status_: Annotated[str, Query(alias="status")] = "new",
    sort: str = "score",
    min_score: Annotated[float, Query(alias="minScore")] = 0,
    channel: str | None = None,
    location: str | None = None,
    remote: str | None = None,
    possibly_closed: Annotated[str | None, Query(alias="possiblyClosed")] = None,
    brief: bool = False,
) -> JobList:
    """`possiblyClosed`: absent for the main list, which leaves those jobs out (LIFE-03); `only`
    for just them; `all` for both. `brief`: each post cut to a few lines (`store.brief_job`)."""
    if status_ == "hidden":
        raise ApiError(400, "VALIDATION", "Hidden jobs have no score to rank. Read them from /jobs/meta instead.")
    st = status_ if status_ in STATUSES else "new"
    which = {"only": True, "all": None}.get(possibly_closed or "", False)
    filters = {"min_score": min_score, "channel": channel, "location": location, "remote": remote}
    # 3 Dec: the list built once, with both kinds, and split here. It was built twice, the second
    # time only to count the possibly closed, and each build reads and scores every job.
    both = s.list_jobs(st, "date" if sort == "date" else "score", **filters, possibly_closed=None)
    if brief:  # 21 Dec (page speed): the Jobs screen's list, whose posts it fetches one at a time when opened
        both = [brief_job(j) for j in both]
    return JobList(
        items=both if which is None else [j for j in both if j.possibly_closed == which],
        possibly_closed=sum(1 for j in both if j.possibly_closed is True) if which is False else 0,
    )


@router.get("/jobs/meta")
def shortlist_meta(s: S) -> ShortlistMeta:
    return s.shortlist_meta()


@router.get("/jobs/meta/head")
def shortlist_head(s: S) -> ShortlistHead:
    """21 Dec (page speed): what the Jobs screen shows above its list; the rest of the meta streams in."""
    return s.shortlist_head()


@router.post("/jobs/import", status_code=status.HTTP_201_CREATED)
def import_job(s: S, body: Annotated[ImportUrlIn | ImportTextIn, Body()]) -> ScoredJob:
    """ATS-04: a URL or a pasted description. LinkedIn URLs are refused without any request."""
    if isinstance(body, ImportUrlIn):
        return s.import_job(url=body.url)
    return s.import_job(text=body.text)


@router.get("/jobs/clear")
def clear_preview(_admin: Admin, s: S) -> JobsCleared:
    """SRCH-27: what "Clear jobs" would remove, for the confirm to name. Gated like the clear."""
    return s.clear_preview()


@router.post("/jobs/clear")
def clear_jobs(actor: Admin, s: S) -> JobsCleared:
    """SRCH-27: delete every job, application and pack, so the next search starts from nothing.

    A testing control (`allow_clear_jobs`). The CV, profile, settings and both spend ledgers stay.
    15 Dec (M42): an admin action (`require_admin`: the role, and aal2 when hosted), audited.
    """
    cleared = s.clear_jobs()
    admin_audit(s.s, actor, "jobs.clear", target=actor, detail=cleared.model_dump(by_alias=True))
    return cleared


@router.get("/jobs/{job_id}")
def get_job(s: S, job_id: str) -> ScoredJob:
    return s.get_job(job_id)


@router.post("/jobs/{job_id}/summary")
def summarise_job(s: S, job_id: str) -> ScoredJob:
    """The post in a minute's reading, written on click and kept until the post changes."""
    return s.summarise_job(job_id)


@router.post("/jobs/{job_id}/translate")
def translate_job(s: S, job_id: str, to: Annotated[str | None, Query()] = None) -> JobTranslationOut:
    """4 Dec (M13): the job ad in `to` (en, de, fr or es; the person's language when not given), as
    Markdown — one fast-tier call on the first click, kept until the post changes. 409 when the ad
    is already in `to`, 422 when there is no ad. Scoring keeps reading the original."""
    return s.translate_job(job_id, to)


# Before `/jobs/{job_id}/read`, which would otherwise take "previews" for a job's id.
@router.post("/jobs/previews/read")
def read_previews(s: S, body: PreviewsReadIn) -> RunIds:
    """23 Nov (SRCH-26): many previews read in full and scored as one run — the best N the section
    lists, or the ones ticked — on the run panel with progress and Cancel. Lookups through the
    search lookup client and its reserve, the day's scoring limit (MATCH-05) and the week's budget
    (COST-01) before each round; never hidden for where they are, and no fit bar, as for one read.
    The demo reads its fixtures' ads (DEMO-02: no request)."""
    from ..graphs import preview_reads

    run_id, ids = s.start_read_previews(body)
    s.defer(lambda: preview_reads.run_async(run_id, ids), name=f"read_previews:{run_id}")
    return RunIds(run_ids=[run_id])


@router.post("/jobs/{job_id}/read")
def read_preview(s: S, job_id: str) -> PreviewRead:
    """21 Nov: "Read the full ad" on a preview — one lookup for the employer's own posting, the
    read ladder on it, and a score, which counts towards the day's scoring limit (MATCH-05). With
    no original it is scored on the job API's summary, rough-only (MATCH-04). Never requests the
    job API's tracked link (SRCH-32)."""
    return s.read_preview(job_id)


@router.post("/jobs/{job_id}/decision")
def decide(s: S, job_id: str, body: DecisionIn) -> ScoredJob | Job:
    """Gate 1: approve, snooze (1, 3 or 7 days) or reject (G1-02). Every decision is logged (MATCH-06).

    The decision is saved before the response goes out; the pack is drafted after it, by the
    application graph, so the person isn't left waiting on a model call.
    """
    if body.action == "approve" and not environment().wera_demo_mode and s.get_job_status(job_id) != "preview":
        # LIFE-05: a pack is model calls and the person's time — make sure the job is still there
        # first. Free (a feed or one page), and only a definite answer stops it: "gone" closes the
        # job and `decide` then refuses with JOB_CLOSED; anything less goes ahead. A preview
        # (21 Nov) is read in full by `decide` instead, and its only link may be a job API's
        # tracked one, which is never requested (SRCH-32).
        from ..graphs import recheck

        if recheck.check_one(job_id, force=True) == "gone":
            s.s.expire_all()
    job = s.decide(job_id, body)
    if body.action != "unhide":
        resume = {"action": body.action, "applicationId": s.started_application_id, "note": body.reason}
        s.defer(lambda: advance(job_id, resume), name=f"gate1:{job_id}")
    return job


def asked_for_ad(exc: FullAdNeeded) -> JSONResponse:
    """23 Nov (MATCH-04): `409 FULL_AD_NEEDED`, returned rather than raised so the request's work
    commits first — the note that the lookup found nothing. Nothing is redrafted."""
    return JSONResponse(error_body(exc.code, exc.message, exc.fields), status_code=409)


@router.post("/jobs/{job_id}/description")
def job_description(s: S, job_id: str, body: DescriptionIn) -> ScoredJob | Job:
    """23 Nov (MATCH-04): the full ad for a job WERA has only a summary of — pasted (`text`) or
    looked for again (`find`).

    A job whose pack is waiting for review has the pack redrafted from the ad (Gate 2's "Request
    changes", with no note); looking again that finds nothing answers `409 FULL_AD_NEEDED` and
    changes nothing. A job not yet approved is then approved, as `POST .../decision` would — 6 Dec:
    that approve looks for the ad itself and drafts from the summary when it isn't found, so `find`
    there is a plain approve, and "draft from the summary anyway" is gone with the question it
    answered."""
    if not body.text and not body.find:
        raise ApiError(422, "VALIDATION", "Paste the full ad, or ask WERA to look for it.")
    app = s.open_application(job_id)
    if app is not None:
        if app.status not in ("ready_for_review", "changes_requested"):
            raise ApiError(409, "INVALID_STATE", "This pack is past review, so WERA won't redraft it.")
        if body.text:
            s.take_pasted_ad(job_id, body.text)
        else:
            try:
                s.full_ad_or_ask(job_id)
            except FullAdNeeded as exc:
                return asked_for_ad(exc)
        s.regenerate(app.id, "")
        s.defer(
            lambda: advance(job_id, {"action": "request_changes", "note": ""}, application_id=app.id),
            name=f"gate2:{job_id}",
        )
        return s.get_job(job_id)
    if body.text:
        s.take_pasted_ad(job_id, body.text)
    job = s.decide(job_id, DecisionIn(action="approve", force=body.force))
    resume = {"action": "approve", "applicationId": s.started_application_id, "note": None}
    s.defer(lambda: advance(job_id, resume), name=f"gate1:{job_id}")
    return job


# ---- applications and Gate 2 ----


@router.get("/applications")
def list_applications(s: S) -> ApplicationList:
    return ApplicationList(items=s.list_applications())


@router.get("/applications/{app_id}")
def get_application(s: S, app_id: str) -> ApplicationWithJob:
    return s.get_application(app_id)


@router.patch("/applications/{app_id}")
def patch_application(s: S, app_id: str, body: ApplicationPatchIn) -> ApplicationWithJob:
    """Tracker updates: status (only §7.2 transitions), notes, and the applied, follow-up and
    interview dates (TRK-02/04)."""
    job_id = s.application_job_id(app_id)
    out = s.patch_application(app_id, body)
    if body.status == "discarded":
        # Gate 2, the third option: the thread ends rather than being left waiting.
        s.defer(lambda: advance(job_id, {"action": "discard"}), name=f"gate2:{job_id}")
    return out


@router.post("/applications/{app_id}/regenerate")
def regenerate(s: S, app_id: str, body: RegenerateIn) -> ApplicationWithJob:
    """Gate 2 "Request changes": the note goes to the writer and the pack is drafted again."""
    note = body.note[:1000]
    job_id = s.application_job_id(app_id)
    out = s.regenerate(app_id, note)
    s.defer(lambda: _redraft(job_id, note, app_id), name=f"gate2:{job_id}")
    return out


async def _redraft(job_id: str, note: str, app_id: str) -> None:
    """4 Dec (M10): keywords read before today's extraction are read again first, then the pack is
    drafted. A failed refresh drafts with the keywords already held, as before."""
    import asyncio

    import logfire

    def refresh() -> None:
        with transaction() as session:
            Store(session).refresh_keywords(job_id)

    try:
        await asyncio.to_thread(refresh)
    except Exception as exc:  # noqa: BLE001 — a stale list is better than no redraft
        logfire.warn("Couldn't refresh the keywords of {job_id} before redrafting: {error}", job_id=job_id, error=str(exc))
    await advance(job_id, {"action": "request_changes", "note": note}, application_id=app_id)


@router.post("/applications/{app_id}/approve")
def approve(s: S, app_id: str) -> ApplicationWithJob:
    """Gate 2 approval. Only a person can move an application to approved (§7.2)."""
    job_id = s.application_job_id(app_id)
    out = s.approve_pack(app_id)
    s.defer(lambda: advance(job_id, {"action": "approve"}), name=f"gate2:{job_id}")
    return out


@router.patch("/documents/{doc_id}")
def edit_document(s: S, doc_id: str, body: DocumentPatchIn) -> ApplicationWithJob:
    """G2-02: in-place edits are saved as a new version, marked "edited by you", and not re-guarded."""
    return s.edit_document(doc_id, body)


@router.post("/applications/{app_id}/company-brief")
def company_brief(s: S, app_id: str) -> ApplicationWithJob:
    """Learn about the company: its post and its own About page, each item quoted and checked."""
    return s.company_brief(app_id)


@router.post("/applications/{app_id}/letter/rewrite")
def rewrite_letter(s: S, app_id: str) -> ApplicationWithJob:
    """Redraft the letter alone, with the company brief. The review screen polls until it's back."""
    return s.rewrite_letter(app_id)


@router.get("/applications/{app_id}/compare")
def compare_application(s: S, app_id: str) -> AtsCompare:
    """ATSC-08 (20 Nov): the job ad beside the CV, each of the post's keywords highlighted where it
    is — found by the ATS report's own matcher, on the text the report measures. Read only."""
    from ..domain.vocab import master_cv_text
    from ..nodes.ats import compare

    pack, job, _, text = s.ats_view(app_id)
    view = compare(job, pack.ats.keywords, text, master=master_cv_text(s.cv()))
    # 4 Dec (M13): which job, in which language, so the ad side can offer "Translate".
    return view.model_copy(update={"job_id": job.id, "language": job.language})


@router.post("/applications/{app_id}/ats/recheck")
def recheck_ats(s: S, app_id: str) -> AtsReport:
    """3 Dec: the pack's ATS report measured again against the current master CV, for a pack drafted
    for an older one. Code only — the job's stored keywords, no model call; kept as a new version."""
    return s.recheck_ats(app_id)


@router.get("/applications/{app_id}/writing")
def writing_checks(s: S, app_id: str) -> WritingReport:
    """ATSC-09 (20 Nov): action verbs, numbers, summary length and skills count. Suggestions only;
    the "add a figure" prompts are `cv.profile`'s, read from its cache, so no model is called."""
    from ..domain.writing import writing_report

    _, _, doc, _ = s.ats_view(app_id)
    implied = {a.bullet_id: a.phrase for role in s.cv_profile_cached().professional_history for a in role.implied_achievements}
    return writing_report(doc, s.cv(), implied=implied)


# ---- the CV file (EXP-01, 18 Nov) ----
#
# The CV PDF is rendered here, by RenderCV, from the pack's CV file; the web app renders the
# cover letter and both Word files, and holds the approval gate for every download (G2-03).


@router.get("/applications/{app_id}/cv-file")
def get_cv_file(s: S, app_id: str) -> CvFile:
    """The RenderCV file the CV PDF is made from, with what it prints. No contact details."""
    return s.cv_file(app_id)


@router.put("/applications/{app_id}/cv-file")
def put_cv_file(s: S, app_id: str, body: CvFileIn) -> CvFileSaved:
    """Save the person's file (or reset it to WERA's); the ATS report is measured against it."""
    file, application = s.save_cv_file(app_id, body)
    return CvFileSaved(file=file, application=application)


@router.post("/applications/{app_id}/cv-file/preview")
def preview_cv_file(s: S, app_id: str, body: CvFileIn) -> CvPreview:
    """The file as page images, for the editor. Saves nothing."""
    return s.preview_cv_file(app_id, body)


@router.get("/applications/{app_id}/cv.pdf")
def cv_pdf(s: S, app_id: str) -> Response:
    """The CV PDF with contact details (EXP-02). Only the web app calls this, and it gates and
    lints the file before a person receives it."""
    return Response(s.cv_pdf(app_id), media_type="application/pdf", headers={"cache-control": "no-store"})


# ---- intake ----


@router.get("/intake/estimate")
def estimate(s: S, channels: str | None = None) -> Estimate:
    chosen = [c for c in channels.split(",") if c in CHANNELS] if channels else CHANNELS
    return s.estimate(chosen)


def _hand_person(request: Request, run_ids: list[str]) -> None:
    """SRCH-32: who started this search, for Careerjet, handed to the run through Redis (an hour).
    Only what the web proxy forwards; without it Careerjet is skipped and says why."""
    from ..sources import feeds, targets

    ip, agent = request.headers.get("x-wera-person-ip"), request.headers.get("x-wera-person-ua")
    if not ip or not agent or environment().wera_demo_mode:
        return
    try:
        client = targets.connect()
    except ApiError:
        return
    for run_id in run_ids:
        feeds.remember_person(client, run_id, feeds.Person(ip=ip, user_agent=agent))


@router.post("/intake/run")
def start_run(s: S, body: RunIn, request: Request) -> RunIds:
    """UX-01: the run's rows exist before the response, so the UI can poll immediately; the
    fetching happens afterwards, outside this request's transaction."""
    chosen = [c for c in (body.channels if body.channels is not None else CHANNELS) if c in CHANNELS]
    if not chosen:
        raise ApiError(422, "VALIDATION", "Choose at least one channel.")
    ids = s.start_runs(chosen)
    if "board_search" in ids:
        _hand_person(request, [ids["board_search"]])
    if not environment().wera_demo_mode:
        # DEMO-02: demo runs are simulated against the fixtures and make no outbound request.
        s.defer(lambda: run_intake(chosen, ids), name=f"intake:{','.join(chosen)}")
    return RunIds(run_ids=list(ids.values()))


@router.get("/upskills")
def get_upskills(s: S, days: int = Query(60, ge=7, le=365), family: str | None = Query(None, max_length=32)) -> UpskillsReport:
    """UPSK-01: the skills the person's jobs ask for that their CV doesn't show. No model call."""
    from ..services import upskills
    from ..services.store import get_kv

    field = (get_kv(s.s, "target_matrix") or {}).get("field")
    # UPSK-07 (21 Nov): the target titles say the person's own role family; `family` filters to one.
    titles = s.get_profile().titles
    cv = s.cv()
    out = upskills.report(s.s, cv, now=s.now, days=days, field=field, titles=titles, family=family or None)
    out.version = upskills.version(s.s, cv, titles=titles)
    # UPSK-08 (23 Nov): the analyst's summary for this CV version, and what adding a skill sets off.
    from ..services.upskills_analyst import summary_for

    out.summary = summary_for(s.s, cv.version)
    out.rescore_jobs, out.score_allowance = s.rescored_on_save(), s.score_allowance()
    return out


@router.get("/upskills/version")
def get_upskills_version(s: S) -> UpskillsVersion:
    """22 Nov: what the report would be built from, cheaply — the Upskills page polls it and
    refreshes when it moves (a search's scores, a near miss read after it, a decision)."""
    from ..services import upskills

    return UpskillsVersion(version=upskills.version(s.s, s.cv(), titles=s.get_profile().titles))


@router.get("/upskills/summary")
def get_upskills_summary(s: S) -> UpskillsAiSummaryState:
    """3 Dec: the AI summary kept for the current report version; else the newest older one,
    marked stale; else none. Free: never a model call."""
    from ..services import upskills, upskills_summary

    return upskills_summary.state(s.s, upskills.version(s.s, s.cv(), titles=s.get_profile().titles))


@router.post("/upskills/summary")
def write_upskills_summary(s: S, force: bool = False) -> UpskillsAiSummary:
    """3 Dec: the AI summary for the current report version — the kept one, unless `force`; else
    written now with one `upskills.summary` call (budget, key and reply errors as usual)."""
    from ..services import upskills, upskills_summary
    from ..services.store import get_kv

    cv, titles = s.cv(), s.get_profile().titles
    field = (get_kv(s.s, "target_matrix") or {}).get("field")
    report = upskills.report(s.s, cv, now=s.now, field=field, titles=titles)
    version = upskills.version(s.s, cv, titles=titles)
    return upskills_summary.write(s.s, cv, report, version=version, now=s.now, force=force)


@router.post("/upskills/summary/line")
def suggest_upskills_line(s: S, body: UpskillsLineIn) -> UpskillsLine:
    """4 Dec (M7): Luna's suggested CV bullet for a skill the person says they have — one
    `upskills.line` call, held to the CV. Saves nothing: the page saves the line, as edited, with
    the skill in one CV save when the person presses Save. 422 when the CV has no role for it."""
    from ..services import upskills, upskills_summary
    from ..services.store import get_kv

    cv, titles = s.cv(), s.get_profile().titles
    field = (get_kv(s.s, "target_matrix") or {}).get("field")
    report = upskills.report(s.s, cv, now=s.now, field=field, titles=titles)
    return upskills_summary.suggest_line(s.s, cv, report, body.term, body.role_id)


@router.get("/learning/suggestions")
def learning_suggestions(s: S) -> SuggestionList:
    """MATCH-13: profile changes the person's Gate 1 decisions point at. Nothing is applied."""
    return s.learning_suggestions()


# `:path` (22 Nov): a suggested title can carry a slash ("Equity Analyst/in …"), and so can its id;
# the browser encodes it, the server decodes it before routing, and a plain segment then 404'd.
@router.post("/learning/suggestions/{suggestion_id:path}/accept")
def accept_suggestion(s: S, suggestion_id: str) -> SearchProfile:
    return s.accept_suggestion(suggestion_id)


@router.post("/learning/suggestions/{suggestion_id:path}/dismiss")
def dismiss_suggestion(s: S, suggestion_id: str) -> SuggestionList:
    return s.dismiss_suggestion(suggestion_id)


@router.post("/jobs/seen")
def mark_all_seen(s: S) -> dict[str, int]:
    """SRCH-25: "Mark all seen" — every job tagged New loses the tag."""
    return {"marked": s.mark_all_seen()}


@router.post("/jobs/{job_id}/seen")
def mark_seen(s: S, job_id: str) -> dict[str, bool]:
    """SRCH-25: the person opened this job's details, so it is no longer new.

    A body rather than a 204: the web proxy passes responses through as text, and a 204 with a
    body — even an empty string — is a response `fetch` refuses to construct.
    """
    s.mark_seen(job_id)
    # LIFE-05: the person is looking at it, so find out whether it is still there — in the
    # background, after the response, and only if nobody has asked in the last day.
    if not environment().wera_demo_mode:
        from ..graphs import recheck

        s.defer(lambda: recheck.check_one_async(job_id), name=f"check:{job_id}")
    return {"seen": True}


@router.post("/jobs/recheck")
def recheck_jobs(s: S) -> Started:
    """SRCH-13: ask whether the shortlist's postings still exist, now rather than at 07:00.

    Spends no Firecrawl credits and makes no model calls — employers' own feeds, plain HTTP, and
    a headless browser for the pages that render their closure client-side. So there is no budget
    to check and no reason to make anyone wait for it: it runs in the background and the Jobs
    screen shows what the last sweep found.

    `force`, because a person pressing this has decided it is worth doing whatever the
    twenty-hour rule thinks.
    """
    from ..graphs import recheck

    if environment().wera_demo_mode:
        # DEMO-02: the demo makes no outbound request, so there is nothing honest to check.
        raise ApiError(409, "DEMO_MODE", "Demo mode makes no outbound requests, so there's nothing to check.")
    s.defer(lambda: recheck.run_async(force=True), name="recheck:manual")
    return Started()


@router.post("/intake/score-more")
def score_more(s: S, request: Request) -> RunIds:
    """MATCH-05: call up the next batch from the broad search's pool.

    No channels and no fetching — the jobs are already stored, they just have no score yet. Like
    `/intake/run`, the row exists before the response so the screen can poll it immediately.
    """
    ids = s.start_score_more()
    run_id = ids.run_ids[0]
    _hand_person(request, [run_id])
    if not environment().wera_demo_mode:
        # DEMO-02: a demo run is animated by `settle()` against the fixtures instead.
        s.defer(lambda: run_rescore(run_id, "score_more"), name=f"score_more:{run_id}")
    return ids


@router.post("/intake/rescore")
def rescore_board(s: S, scope: str = "board") -> RunIds:
    """CV-08 (18 Nov): re-score the board's stale scores, offered once the review list is done."""
    ids = s.start_rescore("review" if scope == "review" else "board")
    run_id, chosen = ids.run_ids[0], "review" if scope == "review" else "board"
    if not environment().wera_demo_mode:
        s.defer(lambda: run_rescore(run_id, "rescore", scope=chosen), name=f"rescore:{run_id}")
    return ids


@router.get("/intake/runs/{run_id}")
def get_run(s: S, run_id: str) -> IntakeRun:
    return s.get_run(run_id)


@router.post("/intake/runs/{run_id}/cancel")
def cancel_run(s: S, run_id: str) -> IntakeRun:
    return s.cancel_run(run_id)


# ---- CV and profile ----


@router.get("/cv")
def get_cv(s: S) -> MasterCV:
    """The master CV without contact details (those are fetched separately; CV-06)."""
    return s.cv()


@router.put("/cv")
def put_cv(s: S, body: MasterCV, replace: bool = False, fresh: bool | None = None) -> CvVersion:
    """An edit by default, which never deletes anything. `replace` is a new CV from an upload or
    import, where `fresh` chooses between keeping the jobs (re-scored) and starting over (18 Nov)."""
    version = s.put_cv(body, replace=replace, fresh=fresh)
    if replace:
        # 15 Dec (M46): a new CV from an upload or import; an edit isn't a funnel step.
        capture("cv_uploaded", {"version": version, "fresh": bool(fresh)}, session=s.s)
    return CvVersion(version=version, cleared_jobs=s.cleared_jobs)


@router.post("/cv/preview")
def preview_cv(s: S, body: Annotated[dict[str, Any], Body()], pages: bool = True) -> MasterCvPreview:
    """CV-10 (23 Nov): the master CV in the editor, saved or not, as the pages it prints, with each
    line's writing checks. Saves nothing and calls no model; a half-typed CV answers with issues.
    `pages=false` checks the lines only, for an editor with its preview pane closed."""
    from datetime import UTC, datetime

    from ..services import cv_insights

    implied = {a.bullet_id: a.phrase for role in s.cv_profile_cached().professional_history for a in role.implied_achievements}
    on = datetime.fromtimestamp(s.now / 1000, UTC)
    return cv_insights.preview(body, contact=s.get_contact(), on=on, implied=implied, pages=pages)


@router.get("/cv/insights")
def get_cv_insights(s: S) -> CvInsights:
    """CV-11 (23 Nov): how the saved master CV performs against the recent jobs, by line id and by
    skill, with the skills to add from Upskills' quick wins. No model call."""
    from ..services import cv_insights

    return cv_insights.for_store(s)


@router.get("/cv/strength")
def get_cv_strength(s: S) -> CvStrength:
    """4 Dec (M9): the master CV reviewed against every job its searches scored in the window — the
    mean fit, its parts, each search title and the top gaps — with the review kept for this version
    (else the last one, marked stale). No model call."""
    from ..services import cv_strength

    return cv_strength.for_store(s)


@router.post("/cv/strength/review")
def write_cv_review(s: S, force: bool = False) -> CvReview:
    """4 Dec (M9): Luna's review of the strength numbers — the kept one for this version unless
    `force`, else written now with one `cv.review` call (budget, key and reply errors as usual)."""
    from ..services import cv_strength

    cv = s.cv()
    strength = cv_strength.build(s.s, cv, s.get_profile(), s.now)
    return cv_strength.write_review(s.s, strength, s.now, force=force, cv=cv)


@router.post("/cv/upgrade")
def upgrade_cv(s: S, body: UpgradeIn) -> UpgradeProposal:
    """7 Dec (M26): "Upgrade your CV" — the person's paragraph about a new or left-out role or
    project, written by Luna as bullets with the skills it shows (one `cv.upgrade` call, held to the
    paragraph and the CV). Saves nothing: the page stages it, and "Update CV" saves it as an edit.
    422 before any call for a role the CV doesn't have or a new entry missing its details."""
    from ..services import cv_upgrade

    return cv_upgrade.propose(s.s, s.cv(), body)


@router.get("/cv/improve/keywords")
def improve_keywords(s: S) -> ImproveKeywords:
    """15 Dec (M49): "Improve with Luna", step one — the keywords the person's jobs ask for that the CV
    backs (offered by default) and the gaps (ticked only where true). From the Upskills report; no
    model call."""
    from ..services import cv_improve

    return cv_improve.keywords(s.s, s.cv(), s.get_profile(), s.now)


@router.post("/cv/improve")
def improve_cv(s: S, body: ImproveIn) -> ImproveProposal:
    """15 Dec (M49): "Improve with Luna" — the summary, every bullet and the skills list rewritten
    shorter and stronger with the allowed keywords (one `cv.improve` call, each line held to its
    original). Saves nothing: the page stages the lines the person accepts, and "Update CV" saves.
    422 before any call for a CV with no lines, or a ticked gap that isn't on the list now."""
    from ..services import cv_improve

    cv, profile = s.cv(), s.get_profile()
    offered = cv_improve.keywords(s.s, cv, profile, s.now)
    return cv_improve.propose(s.s, cv, body, offered=offered, titles=list(profile.titles))


@router.get("/cv/lines")
def cv_lines(s: S) -> dict[str, CvLine]:
    return s.cv_lines()


@router.get("/cv/profile")
def cv_profile(s: S) -> CvProfile:
    """The candidate rubric for the current CV. The first read after a save makes one model call."""
    return s.cv_profile()


@router.get("/strategy")
def get_strategy(s: S) -> TargetMatrix | None:
    """The Strategist's current matrix, or null when there is none for this CV and profile. Free."""
    return s.strategy()


@router.post("/strategy")
def refresh_strategy(s: S) -> TargetMatrix:
    """Run the Strategist: one scoring-tier call, plus a robots.txt fetch per board it proposes."""
    return s.refresh_strategy()


@router.post("/cv/import")
def import_cv(s: S, body: CvImportIn) -> MasterCV:
    """Returns a proposed CV; nothing is saved until PUT /cv (CV-03)."""
    if not body.yaml.strip():
        raise ApiError(422, "VALIDATION", "Paste or choose a YAML file.")
    return s.import_cv_yaml(body.yaml)


@router.post("/cv/parse")
def parse_cv(s: S, body: CvParseIn) -> CvProposal:
    """CV-03: a CV read out of an uploaded PDF or DOCX. Returns a proposal only (CV-03), with the
    contact details its header gives (6 Dec), which are saved only if the person keeps them."""
    if not body.text.strip():
        raise ApiError(422, "VALIDATION", "Choose a file, or paste your CV's text.")
    return s.parse_cv_text(body.text)


@router.get("/cv/contact")
def get_contact(s: S) -> Contact:
    return s.get_contact()


@router.put("/cv/contact")
def put_contact(s: S, body: Contact) -> Contact:
    return s.put_contact(body)


@router.get("/profile")
def get_profile(s: S) -> SearchProfile:
    return s.get_profile()


@router.put("/profile")
def put_profile(s: S, body: SearchProfile) -> SavedProfile:
    saved = s.put_profile(body)
    # 19 Dec: onboarding ends with the first profile save, so the welcome email goes now (once per new,
    # confirmed account; after this request commits, off the request).
    from ..services import email_welcome

    email_welcome.after_onboarding(s.s, s.account)
    # 15 Dec (M46): counts only, never the titles or places themselves.
    capture(
        "profile_saved",
        {"titles": len(saved.titles), "countries": len(saved.countries), "moved": s.where_change is not None},
        session=s.s,
    )
    return SavedProfile(**saved.model_dump(), refiltered=s.where_change)


@router.post("/profile/generate")
def generate_profile(s: S) -> ProfileProposalResult:
    """PRF-01, PRF-04: propose a profile from the CV and show the diff. Saves nothing."""
    return s.generate_profile()


# ---- job preferences: the Job Type QA (PRF-07, 1 Dec) ----


@router.get("/persona")
def get_persona(s: S) -> JobPreferences:
    """The account's answers, or `404 NOT_ANSWERED`: skipped, or not asked yet."""
    from ..services import persona

    return persona.get(s.s)


@router.put("/persona")
def put_persona(s: S, body: JobPreferences) -> JobPreferences:
    """Replace the answers. They lean the next profile proposal; nothing else changes now."""
    from ..services import persona

    return persona.save(s.s, body, s.now)


@router.get("/persona/options")
def persona_options() -> PersonaOptions:
    """The role families and industries the QA offers, with their labels. Free; no account data."""
    from ..services import persona

    return persona.options()


@router.get("/persona/suggestions")
def persona_suggestions(s: S) -> list[FamilySuggestion]:
    """19 Dec: the role families the saved CV points to, for onboarding's "Roles you fit". Read from the
    CV's titles and degrees, no model call; `503 NOT_SEEDED` before a CV is saved."""
    from ..domain.role_family import suggest

    return suggest(s.cv())


# ---- the master cover letter (6 Dec) ----


@router.get("/letter/master")
def get_master_letter(s: S) -> MasterLetter | None:
    """The account's own cover letter, or `null` when it has none (optional). 20 Dec: was a 404
    `NO_MASTER_LETTER`, which the browser logged as an error on every Master CV visit."""
    from ..services import master_letter

    return master_letter.load(s.s)


@router.put("/letter/master")
def put_master_letter(s: S, body: MasterLetterIn) -> MasterLetter:
    """Replace it with the paragraphs the person checked. Packs drafted from now on adapt it."""
    from ..services import master_letter

    return master_letter.save(s.s, body.paragraphs, s.now)


@router.delete("/letter/master")
def delete_master_letter(s: S) -> None:
    """Remove it: letters go back to being written from the CV alone. Answers `null`, not 204, so
    the web app's proxy can pass the body through as it does every other."""
    from ..services import master_letter

    master_letter.delete(s.s)


@router.post("/letter/master/parse")
def parse_master_letter(s: S, body: MasterLetterParseIn) -> MasterLetter:
    """A letter's body paragraphs read out of an upload or pasted text, in code. Saves nothing."""
    from ..services import master_letter

    return master_letter.proposal(s.s, body.text)


# ---- settings ----


@router.get("/settings")
def get_settings(s: S) -> SettingsResponse:
    """Non-secret settings plus key status (set / missing). Key values never leave (SET-01, SET-07)."""
    return s.get_settings()


@router.put("/settings")
def put_settings(s: S, body: SettingsPatch) -> SettingsResponse:
    return s.put_settings(body)


@router.post("/email/unsubscribe", status_code=status.HTTP_204_NO_CONTENT)
def email_unsubscribe(body: EmailOffIn, request: Request) -> Response:
    """5 Dec: a new-jobs email's off switch, from the signed link (`email/links.py`). The web app names
    the account the link carries, signed out; the token is what proves the link was ours for it. No
    `Store` dependency: that would create an account for any name before the token was checked."""
    account = request.state.account
    if not email_links.verify(account, body.token):
        raise ApiError(403, "BAD_EMAIL_LINK", "This link isn't valid. Turn the emails off in Settings instead.")
    with transaction(account) as session:
        try:
            data = state.settings_data(session)
        except ApiError:  # no settings, so no email to stop
            return Response(status_code=status.HTTP_204_NO_CONTENT)
        if data.get("emailDigest"):
            state.save_settings_data(session, {**data, "emailDigest": False})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/settings/test/{provider}")
def test_provider(s: S, provider: str) -> TestResult:
    return s.test_provider(provider)


# ---- account (15 Dec, M43) ----


@router.delete("/account")
def delete_account(body: AccountDeleteIn, request: Request) -> AccountErased:
    """Erase the account and everything WERA keeps for it (`services/erase.py`), its Supabase sign-in
    included. The body is the typed confirmation. No `Store` dependency: that would hold a transaction
    open on the rows being deleted, and create the account again first. The local account is refused."""
    from ..services import erase

    done = erase.erase_account(request.state.account)
    return AccountErased(rows=done.rows, redis_keys=done.redis_keys, threads=done.threads, auth_user=done.auth_user)


@router.get("/account/plan")
def account_plan(s: S) -> PlanUsage:
    """15 Dec (M47): the account's plan, its limits and what it has used of each, for Settings' "Your plan"."""
    from ..services import plans

    return plans.usage(s)


@router.get("/account/export")
def export_account(request: Request) -> Response:
    """Everything WERA keeps for the account, as a zip of JSON: one file per table, its rows only."""
    from ..services import erase

    account = request.state.account
    body = erase.export_zip(account)
    return Response(
        body,
        media_type="application/zip",
        headers={"content-disposition": 'attachment; filename="wera-data.zip"', "cache-control": "no-store"},
    )

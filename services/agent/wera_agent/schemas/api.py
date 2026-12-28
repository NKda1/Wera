"""Request bodies and composite responses for the agent's HTTP API (SPEC §9.1)."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .applications import ApplicationListItem, ApplicationStatus, ApplicationWithJob
from .base import Model, Opt, check, fail, required
from .cv_file import CvFile
from .jobs import Job, ScoredJob
from .learning import ReasonCode
from .profile import SearchProfile
from .runs import ChannelSummary


class ErrorDetail(Model):
    code: str
    message: str
    fields: Opt[dict[str, str]] = None


class ApiErrorBody(Model):
    error: ErrorDetail


class NavCounts(Model):
    jobs: int
    review: int
    demo_mode: bool


class FoundCounts(Model):
    total: int
    board: int
    inbox: int
    watchlist: int


class PreviewCutoffs(Model):
    """21 Nov: where a preview's match (`Job.preview_match`) becomes a label on the Jobs screen —
    Strong at `strong` and above, Good at `good` and above, else Possible (`scoring.preview_label`).
    Sent with the previews so the screen and the agent can't disagree on a label."""

    strong: float
    good: float


class PreviewRead(Model):
    """`POST /jobs/{id}/read` (21 Nov): the preview, read in full. `job` is it scored, on the
    shortlist; or, when reading it in full showed the hard filters hide it, `job` is null and
    `hidden_reason` says why. `original`: its employer's own ad was found and read — false when it
    was scored on the job API's summary alone, rough-only (MATCH-04)."""

    job: Opt[ScoredJob] = None
    hidden_reason: Opt[str] = None
    original: bool


# 23 Nov: the most previews one bulk read takes — "Read the best 20", or twenty ticked.
PREVIEWS_READ_MAX = 20


class PreviewsReadIn(Model):
    """`POST /jobs/previews/read` (23 Nov, SRCH-26): previews to read in full as one run — `ids`, the
    ones the person ticked, exactly those; or `best`, the best N the section lists (following its
    "Include other places" switch, those in the person's places first). One of the two."""

    ids: Opt[Annotated[list[str], Field(min_length=1, max_length=PREVIEWS_READ_MAX)]] = None
    best: Opt[Annotated[int, Field(ge=1, le=PREVIEWS_READ_MAX)]] = None

    @model_validator(mode="after")
    def _one(self) -> "PreviewsReadIn":
        if (self.ids is None) == (self.best is None):
            raise fail("one_of", "Say which previews to read: some ids, or how many of the best.")
        return self


class ShortlistHead(Model):
    """21 Dec (page speed): what the Jobs screen needs above its list — the searches running and the
    channels — read in a few statements, so the list needn't wait for the whole `ShortlistMeta`."""

    active_run_ids: list[str]
    channels: list[ChannelSummary]


class ShortlistMeta(Model):
    found: FoundCounts
    channels: list[ChannelSummary]
    # Plain `Job`, not `ScoredJob`: MATCH-01 hides these before any model call, so a hidden job
    # has a reason and never a fit. A sample, capped by `Store.HIDDEN_SHOWN` — `hidden_total` is
    # the real figure.
    hidden: list[Job]
    hidden_total: int
    # Of those, hidden only for not being a target title while plausibly the same work (14 Nov).
    near_misses: int = 0
    # New jobs with no fit report yet: past the day's scoring cap (MATCH-05), or left unscored
    # by a run that stopped. They are not on the shortlist, and saying so beats their absence.
    awaiting_score: int
    # 18 Nov: jobs on the board whose score predates a CV change. After an edit the review list is
    # re-scored at once and these are offered ("Re-score the other N"), not re-scored unasked.
    stale_scores: int = 0
    # The daily scoring limit, so an empty list can say why it is empty and when that changes.
    score_cap_message: str | None = None
    # The jobs themselves, capped the same way `hidden` is. A count alone was all anyone got, so
    # a job WERA had found, stored and filtered *in* was invisible until something scored it —
    # which, before `jobs_needing_score`, could be never. `Job` rather than `ScoredJob` for the
    # same reason as `hidden`: there is no fit report to show, and inventing a zero would read as
    # a verdict rather than a queue position.
    awaiting: list[Job] = []
    # SRCH-26: the most "Find more" brings — the search's own 8–12 ceiling. From config, so the
    # button promises what the run will deliver, and readable when no run is in flight.
    find_more_size: int = 12
    snoozed: int
    rejected: int
    active_run_ids: list[str]
    # 21 Nov: leads found and kept but not read (`status: preview`), best match first, capped by
    # `Store.PREVIEWS_SHOWN` — `previews_total` is the count. Plain `Job`s: nothing has scored them.
    previews: list[Job] = []
    previews_total: int = 0
    preview_cutoffs: Opt[PreviewCutoffs] = None
    # 23 Nov (SRCH-32): of every preview, how many the location rule alone would hide — tagged
    # "Outside your places" — whether or not they are listed; and whether they are (the person's
    # "Include other places" switch, `Settings.show_previews_outside_places`). Off, `previews` and
    # `previews_total` leave them out.
    previews_outside: int = 0
    show_previews_outside_places: bool = True


class SiteOption(Model):
    domain: str
    name: str
    reviewed: bool
    # SRCH-11: where this board's jobs are, so the profile screen can offer countries and
    # regions rather than asking someone to know which domain covers Amsterdam. Empty
    # `countries` means the board makes no geographic claim and is searched for anywhere.
    countries: list[str] = []
    region: str = "global"
    # SRCH-12: a board WERA proposed and nobody has decided on yet. `proposed` is derived rather
    # than stored, so the screen and the file can't disagree about what is waiting.
    proposed: bool = False
    declined: bool = False
    discovered_on: Opt[str] = None
    matched: Opt[str] = None  # the target title whose search turned this board up
    robots_ok: Opt[bool] = None  # None means "couldn't check", which the card says out loud
    examples: list[str] = []  # real postings to look at before deciding


class PlaceOption(Model):
    """SRCH-11: a country the profile can target, and what would search it there.

    Offered whether or not a reviewed board covers it — the open web search reaches every one,
    and the job APIs most — so the picker is no longer limited to where the boards happen to be.
    """

    code: str  # ISO 3166-1 alpha-2, upper case
    name: str
    region: str
    boards: list[str] = []  # reviewed boards that name this country
    feeds: list[str] = []  # job APIs that would be asked here, from an interactive search
    # 17 Nov: one of its region's main markets (a job API covers it), which the region's checkbox
    # ticks; and whether WERA searches it at all — false only for a saved country outside the
    # markets, listed so the picker can name it.
    main: bool = False
    searched: bool = True


class SiteReviewIn(Model):
    """SRCH-04: a recorded human decision about a board WERA proposed.

    `approve` means the person read the site's terms and robots.txt. Nothing in the code can
    assert that on their behalf, which is why this is an explicit action rather than a flag.
    """

    action: Literal["approve", "decline"]


class EmailOffIn(Model):
    """5 Dec: the signed token from a new-jobs email's "Turn these emails off" link (`email/links.py`)."""

    token: str = Field(min_length=1, max_length=128)


class JobList(Model):
    items: list[ScoredJob]
    next: None = None
    # LIFE-03: how many jobs in this status nothing has shown open for a week — left off the main
    # list and listed with `?possiblyClosed=only`. Zero when this *is* that list.
    possibly_closed: int = 0


class ApplicationList(Model):
    items: list[ApplicationListItem]


class TestResult(Model):
    ok: bool
    code: Opt[str] = None
    message: str


class Started(Model):
    """Work set off in the background, with nothing to return yet.

    Used where the answer is "yes, it's running" rather than a result: the lifecycle sweep is
    minutes of HTTP against other people's boards, and the screen reads what it found from
    `ShortlistMeta` once it has finished.
    """

    started: bool = True


class CvVersion(Model):
    version: int
    # How many jobs saving this CV cleared (starting fresh on a new CV). Zero on the ordinary path,
    # where the shortlist is re-scored instead and nothing is lost. Reported so the CV page can
    # say what happened — a list that empties itself without a word reads as a bug, whoever
    # asked for it.
    cleared_jobs: int = 0


class ListDiff(Model):
    """What a regenerated profile would do to one list field (PRF-04)."""

    added: list[str]
    removed: list[str]
    kept: list[str]


class ScalarDiff(Model):
    from_: str = Field(alias="from")
    to: str


class ProfileProposalResult(Model):
    """A proposed profile and what it would change. Nothing is saved until the person PUTs it."""

    proposed: SearchProfile
    diff: dict[str, ListDiff | ScalarDiff]
    cv_version: int


# ---- Request bodies ----


class DecisionIn(Model):
    action: Literal["approve", "snooze", "reject", "unhide"]
    days: Opt[Literal[1, 3, 7]] = None
    # MATCH-11: the chip the person picked, and anything they wrote, kept apart — the dialog used
    # to send one or the other, and learning can only read the first.
    reason_code: Opt[ReasonCode] = None
    reason: Opt[Annotated[str, Field(max_length=200)]] = None
    force: Opt[bool] = None


class DescriptionIn(Model):
    """23 Nov (MATCH-04): `POST /jobs/{id}/description`, for a job WERA has only a summary of.

    * `text` — the full ad, pasted. Checked like a pasted import (ATS-04) and kept as untrusted
      text; the job is then `full`, `pasted`, and re-scored.
    * `find` — look for the employer's ad once more (the Review screen's "Find the full ad").

    On a job not yet approved, the approve then goes ahead (`force` as on `DecisionIn`); on one with
    a pack waiting for review, the pack is redrafted from the ad. 6 Dec: `anyway` (draft from the
    summary) is gone — an approve drafts from the summary when no ad is found, unasked."""

    text: Opt[Annotated[str, Field(max_length=40_000)]] = None
    find: Opt[bool] = None
    force: Opt[bool] = None


def _is_iso(v: str) -> bool:
    try:
        datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


# A tracker date, as the web app sends it (`toISOString()`): checked to be one, so a bad value is a
# 422 here rather than a crash where the board sorts by it.
IsoTime = Annotated[str, Field(max_length=40), check(_is_iso, "date", "That isn't a date.")]


class ApplicationPatchIn(Model):
    status: Opt[ApplicationStatus] = None
    # With `status: "discarded"`: why, the same reasons as a Gate 1 reject (MATCH-11, 19 Nov).
    reason_code: Opt[ReasonCode] = None
    reason: Opt[Annotated[str, Field(max_length=200)]] = None
    notes: Opt[Annotated[str, Field(max_length=4000)]] = None
    follow_up_at: IsoTime | None = None  # explicit null clears it; absent leaves it alone
    # TRK-02/04 (23 Nov): the date the person applied, asked for when they mark it submitted (a
    # card dragged to Submitted, or "Mark submitted") or corrected later; the follow-up defaults to
    # 7 days after it. And the next interview, cleared by an explicit null like the follow-up.
    submitted_at: Opt[IsoTime] = None
    interview_at: IsoTime | None = None


class DocumentPatchIn(Model):
    target: Annotated[str, required("Which part?")]
    text: Opt[Annotated[str, Field(max_length=4000)]] = None
    bullet_id: Opt[str] = None


class ImportUrlIn(Model):
    url: Annotated[str, required("Paste a link")]


class ImportTextIn(Model):
    text: Annotated[str, check(lambda v: len(v) >= 20, "too_short", "Paste the full description")]


class RegenerateIn(Model):
    note: str = ""


class CvFileSaved(Model):
    """A saved CV file, and the application with its ATS report measured against it."""

    file: CvFile
    application: ApplicationWithJob


class CvImportIn(Model):
    yaml: str = ""


CV_TEXT_MAX = 200_000


class CvParseIn(Model):
    """Text pulled out of an uploaded CV (CV-03).

    The web app does the PDF and DOCX extraction, because that is where the libraries are, and
    sends plain text. So this route never handles a file, and a malformed document fails in the
    browser's own process rather than in the agent.

    15 Dec (M41): at most 200,000 characters. Ten pages of dense CV are about 40,000; past this it
    isn't a CV, and the model would be paid to read it.
    """

    text: str = Field(default="", max_length=CV_TEXT_MAX)


class RunIn(Model):
    channels: Opt[list[str]] = None


class JobsCleared(Model):
    """SRCH-27: what "Clear jobs" removed — or, before it runs, what it would remove."""

    jobs: int
    applications: int
    # Tailored CVs, cover letters and ATS reports: the packs, counted as documents.
    documents: int


class JobTranslationOut(Model):
    """4 Dec (M13): `POST /jobs/{id}/translate` — the ad in `to`, as Markdown. `from` is the language
    WERA read the ad as (`normalise.detect_language`); `cached` is True when the kept translation
    was served and no model was called."""

    text: str
    from_: str = Field(alias="from")
    to: Literal["en", "de", "fr", "es"]
    cached: bool

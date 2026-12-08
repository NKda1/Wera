"""CV strength (4 Dec, M9): the master CV reviewed against every job WERA's searches have scored.

Everything but `verdict` is code over the stored fit reports — the same scores the Jobs screen shows
— so the number is the person's searches' own answer, not a model's opinion of the CV."""

from typing import Literal

from .base import Model, Opt

FitPart = Literal["core", "adjacent", "experience", "eligibility"]


class StrengthPart(Model):
    """One fit sub-score averaged over the jobs (0–10). `weakest` marks the lowest."""

    part: FitPart
    label: str  # "Core skills", "Adjacent skills", "Experience", "Eligibility"
    score: float
    weakest: bool = False


class StrengthSearch(Model):
    """One search title's jobs: how the CV does on what that search finds."""

    title: str
    jobs: int
    score: float  # mean fit total, 0–10
    strong_share: float  # 0–1, jobs at or above `CvStrength.strong_at`
    best_job_id: Opt[str] = None
    best_job_title: Opt[str] = None
    best_score: Opt[float] = None


class StrengthGap(Model):
    """A keyword the jobs ask for and the CV doesn't show, from the Upskills report."""

    term: str
    jobs: int
    status: Literal["quick_win", "missing"]  # on the CV but not listed, or not on it at all
    # 6 Dec (M25): for the review's prompt — of the scored jobs, the share asking; of those asking,
    # the share that require it (a gap only); and a quick win's CV line that already shows it.
    share: Opt[float] = None
    required_share: Opt[float] = None
    line: Opt[str] = None


class ReviewFix(Model):
    """6 Dec (M25): one thing to change on the CV, tied to a reason WERA counted."""

    area: str  # a part label ("Eligibility"), "Search: <title>" or "Skills"
    reason: str  # what WERA counted, with its number
    action: str  # the edit to make on the CV
    term: Opt[str] = None  # a gap term the fix names, so the card can offer Add / "I have this"


class StrengthReason(Model):
    """6 Dec (M25): a reason counted in code over the window's jobs, e.g. "3+ years of experience"
    asked by 41 of 179. Only reasons that apply to at least a tenth of the jobs are kept."""

    kind: Literal["years", "right_to_work", "vetting", "seniority", "degree", "rough"]
    label: str
    jobs: int


class CvReview(Model):
    """Luna's read of the numbers (`cv.review`), kept per CV and strength version.

    6 Dec (M25): a one-sentence `diagnosis` and up to three `fixes`, each tied to a counted reason.
    `text` is the two joined, for readers of the 4 Dec shape and for reviews kept from before."""

    text: str
    version: str
    model: str
    created_at: str
    diagnosis: Opt[str] = None
    fixes: list[ReviewFix] = []


class CvStrength(Model):
    """`GET /cv/strength`. `jobs` 0 means no scored jobs in the window yet: nothing to review."""

    version: str  # changes when the CV or the scored jobs do; a kept review names the one it read
    cv_version: int
    window_days: int
    jobs: int
    score: Opt[float] = None  # mean fit total, 0–10
    strong_at: float  # the fit total counted as a strong match
    strong_share: Opt[float] = None
    parts: list[StrengthPart] = []
    searches: list[StrengthSearch] = []
    gaps: list[StrengthGap] = []
    # The mean over jobs scored against the previous CV version, when there are any to compare.
    previous_score: Opt[float] = None
    previous_cv_version: Opt[int] = None
    review: Opt[CvReview] = None
    review_stale: bool = False  # a review exists, written for an older version
    # 6 Dec (M22): scored jobs whose report was written against an older CV and not yet re-scored.
    # They no longer count towards the score unless no job has a current report yet (`from_previous`).
    stale_jobs: int = 0
    from_previous: bool = False
    rescoring: bool = False  # a re-score run is going: the card polls until it ends
    # 6 Dec (M25): the reasons WERA counted for the review, shown with it.
    reasons: list[StrengthReason] = []

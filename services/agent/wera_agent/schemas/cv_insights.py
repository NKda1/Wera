"""The master CV editor's live preview and insights (CV-10…12, 23 Nov).

`POST /cv/preview` renders the master CV as it stands in the editor, saved or not, and checks how
each line reads; `GET /cv/insights` says how the saved CV performs against the recent jobs: per
line, per skill, and as a whole. Both are read only and make no model call.
"""

from typing import Literal

from .base import Model, Opt
from .cv_file import CvIssue
from .jobs import KeywordCategory
from .pack import WritingTarget

# `domain.writing.check_bullet`'s three, and the line's length (`writing.bullet_length`).
type LineIssue = Literal["weak_verb", "no_verb", "no_number", "too_short", "too_long"]


class CvLineCheck(Model):
    """How one master-CV line reads (ATSC-09's checks, for the master CV). Suggestions only."""

    issues: list[LineIssue]
    words: int
    weak_phrase: Opt[str] = None  # the weak opening it found ("Responsible for")
    suggestions: list[str] = []  # stronger verbs to consider
    # `cv.profile`'s implied result for the line, from its cache: what a number would measure.
    figure_prompt: Opt[str] = None


class CvLineInsight(CvLineCheck):
    """A saved line's checks, and how many of the recent jobs' keywords it carries."""

    jobs: int  # recent jobs asking for at least one keyword the line's text shows
    terms: list[str] = []  # those keywords, most-asked first, up to five


class CvSkillInsight(Model):
    """One skill on the saved list: how many recent jobs ask for it, under any of its spellings."""

    name: str
    jobs: int
    # The kind the posts asking for it give it most (the editor groups chips by it); null when no
    # recent post asks for it.
    category: Opt[KeywordCategory] = None


class CvSkillSuggestion(Model):
    """A skill to add: a quick win from Upskills (UPSK-03) — the posts ask for it and a line of the
    CV already shows it, but the skills list doesn't name it."""

    term: str
    category: Opt[KeywordCategory] = None
    jobs: int
    line: str  # where the CV already shows it
    evidence: Opt[str] = None  # the Upskills analyst's note, once it has labelled the term


class CvReadiness(Model):
    """The header strip: how ready the saved CV is for an ATS, in general rather than per job."""

    jobs: int  # recent scored jobs read (the Upskills window)
    window_days: int
    # Of the skill asks in those jobs (one job asking one skill), the share the skills list names,
    # and the share the CV shows anywhere (the list or a line).
    listed_share: float
    shown_share: float
    # ATSC-09 over every master-CV line: the share opening with an action verb, and stating a number.
    action_share: float
    number_share: float
    lines: int
    summary: WritingTarget
    skills: WritingTarget
    # The drafted packs' ATS scores (0–100), averaged; null without a pack.
    ats_average: Opt[float] = None
    packs: int = 0


class CvInsights(Model):
    """`GET /cv/insights`: how the saved master CV performs, by line id and by skill."""

    cv_version: int
    readiness: CvReadiness
    lines: dict[str, CvLineInsight]  # by line id: every role and project line, and the summary
    skills: list[CvSkillInsight]  # in the CV's order
    suggestions: list[CvSkillSuggestion]
    skills_limit: int  # how many skills a tailored CV lists at most (ATSC-09's 8–15)
    # What a save that changes the skills sets off (CV-08), as Upskills' "Add to my skills" says it.
    rescore_jobs: int = 0
    score_allowance: Opt[int] = None


class MasterCvPreview(Model):
    """`POST /cv/preview`: the master CV in the editor as page images, and how its lines read.
    Issues instead of pages when it won't render — a half-typed CV is not a failure."""

    pages: list[str]  # data:image/png;base64,…
    issues: list[CvIssue]
    lines: dict[str, CvLineCheck] = {}
    summary: Opt[WritingTarget] = None
    skills: Opt[WritingTarget] = None

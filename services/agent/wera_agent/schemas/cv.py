"""Master CV and contact details (SPEC §6.1)."""

import re
from typing import Annotated, Literal

from pydantic import WithJsonSchema

from .base import Model, Opt, check, required

# 6 Dec: a year alone is allowed ("2025"), because CVs write it that way ("2025 to Present",
# "Summer 2025") and padding it to January or December invented a month the person never wrote.
# Stored as written; `domain.dates.ym_bounds` turns it into a month for arithmetic only.
_YM = re.compile(r"^\d{4}(-\d{2})?$")

type YearMonth = Annotated[
    str,
    check(lambda v: bool(_YM.match(v)), "year_month", "Use YYYY or YYYY-MM"),
    WithJsonSchema({"type": "string", "pattern": _YM.pattern}),
]
type SkillLevel = Literal["familiar", "proficient", "expert"]
NonEmpty = Annotated[str, required("This can't be empty")]


class Bullet(Model):
    id: NonEmpty  # "exp-itu-01", stable forever
    text: str
    tags: list[str]


class Role(Model):
    id: NonEmpty
    title: Annotated[str, required("Add a title")]
    org: Annotated[str, required("Add an organisation")]
    location: Opt[str] = None
    # Empty is allowed here and refused on save (`Store.put_cv`). A CV writes dates every way
    # there is, and an uploaded one that couldn't be read for a single "Summer 2024" would fail
    # the whole import — so a date WERA can't read arrives blank for the person to fill in, and
    # cannot be saved that way. The same split as the rest of CV-03: a proposal is permissive,
    # what gets stored is not.
    start: YearMonth | Literal[""]
    # 6 Dec: blank too, for an undated project (`put_cv` still refuses it on experience).
    end: YearMonth | Literal["present", ""]
    bullets: list[Bullet]


class Link(Model):
    label: str
    url: str


class Person(Model):
    name: Annotated[str, required("Add your name")]
    headline: Opt[str] = None
    location: str
    links: list[Link]


class Summary(Model):
    id: NonEmpty
    text: str
    # TAIL-07 (14 Nov): written by WERA from the CV's own lines, for a CV that came without one,
    # and shown on the CV screen as such. Any edit makes it the person's (the editor drops the
    # flag), and from then on it is used exactly as written. Absent on every summary before.
    generated: Opt[bool] = None


class Education(Model):
    id: NonEmpty
    degree: Annotated[str, required("Add a degree")]
    institution: Annotated[str, required("Add an institution")]
    start: Opt[YearMonth] = None
    end: Opt[YearMonth] = None
    notes: Opt[list[Bullet]] = None


class Skill(Model):
    name: NonEmpty
    aliases: Opt[list[str]] = None
    level: Opt[SkillLevel] = None
    # 6 Dec: the CV's own category ("Languages", "AI & agents"), kept from "Languages: …" lines
    # and printed as one line per group, the way the person laid the skills out. None: ungrouped.
    group: Opt[Annotated[str, check(lambda v: len(v) <= 40, "group", "Keep a group name to 40 characters")]] = None


class Language(Model):
    name: str
    level: str


class MasterCV(Model):
    version: Annotated[int, check(lambda v: v >= 0, "version", "Version can't be negative")]  # increments on every save
    person: Person
    summary: Opt[Summary] = None
    experience: list[Role]
    projects: list[Role]  # same shape; org = project name
    education: list[Education]
    skills: list[Skill]
    languages: list[Language]


class Contact(Model):
    """CV-06: stored separately from the CV and never sent to a model."""

    email: str
    phone: Opt[str] = None
    address: Opt[str] = None


class ContactProposal(Model):
    """6 Dec: the contact details found on an uploaded CV, read in code from its text before the
    text is scrubbed for the model (CV-06 unchanged: nothing here is sent to one). Offered beside
    the proposed CV; saved only when the person keeps them (`PUT /cv/contact`)."""

    email: Opt[str] = None
    phone: Opt[str] = None
    location: Opt[str] = None


class CvProposal(Model):
    """`POST /cv/parse`: the proposed CV and the contact details found on it (CV-03)."""

    cv: MasterCV
    contact: Opt[ContactProposal] = None
    # 20 Dec: who read it. "rules" only when the model couldn't (no key, budget, outage): the person is
    # then asked to check every line, since the rule-based reader can be confidently wrong.
    read_by: Literal["model", "rules"] = "model"


type UpgradeKind = Literal["new_role", "add_to_role", "new_project", "add_to_project"]


class UpgradeIn(Model):
    """6 Dec (M26) `POST /cv/upgrade`: a paragraph about experience the CV doesn't show yet, for
    Luna to write as bullets. For an add, `role_id` names the role or project; for a new entry the
    fields describe it. Nothing is saved: the reply is a proposal the person reviews."""

    kind: UpgradeKind
    text: Annotated[str, check(lambda v: 40 <= len(v.strip()) <= 3000, "text", "Write between 40 and 3,000 characters")]
    role_id: Opt[str] = None
    title: Opt[str] = None
    org: Opt[str] = None
    location: Opt[str] = None
    start: Opt[YearMonth | Literal[""]] = None
    end: Opt[YearMonth | Literal["present", ""]] = None


class UpgradeSkill(Model):
    name: str
    group: Opt[str] = None


class UpgradeProposal(Model):
    """The bullets and skills Luna wrote from the paragraph. `role_id` is the role they go under
    (absent for a new entry: the web gives it an id when it is staged)."""

    kind: UpgradeKind
    role_id: Opt[str] = None
    bullets: list[str]
    skills: list[UpgradeSkill]
    model: str


# 15 Dec (M49): "Improve with Luna" — one pass over the summary, every bullet and the skills list.
IMPROVE_MAX_GAPS = 20
IMPROVE_MAX_SKIP = 40


class ImproveTerm(Model):
    """A keyword the jobs ask for that the CV backs: a quick win (a line shows it, the skills list
    doesn't) or a skill the list names. `where` is the line or list that shows it."""

    term: str
    jobs: int
    where: str
    status: Literal["quick_win", "listed"]


class ImproveGap(Model):
    """A keyword the jobs ask for that the CV doesn't show anywhere: worked in only when ticked."""

    term: str
    jobs: int


class ImproveKeywords(Model):
    """`GET /cv/improve/keywords`: what Luna may work into the CV — the backed terms, offered by
    default — and the gaps, offered as a checklist the person ticks only where they're true."""

    jobs: int  # the scored jobs these come from
    backed: list[ImproveTerm]
    gaps: list[ImproveGap]


class ImproveIn(Model):
    """`POST /cv/improve`: the gaps the person ticked as true for them (each must be one the
    keywords list offers now), and the backed terms they unticked. Nothing is saved."""

    gaps: Annotated[
        list[str], check(lambda v: len(v) <= IMPROVE_MAX_GAPS, "gaps", f"Tick at most {IMPROVE_MAX_GAPS} skills")
    ] = []
    skip: Annotated[list[str], check(lambda v: len(v) <= IMPROVE_MAX_SKIP, "skip", f"Leave out at most {IMPROVE_MAX_SKIP}")] = []


class ImproveSummary(Model):
    before: str
    after: str
    keywords: list[str]  # the allowed keywords the line gained


class ImproveLine(Model):
    """One bullet Luna changed, by its id (CV-04: the id stays), with the role or project it's under."""

    id: str
    role_id: str
    before: str
    after: str
    keywords: list[str]


class ImproveSkills(Model):
    """The skills list tidied: deduplicated, cased and ordered, with any keywords `added`. Every name
    in `after` is a skill in `before` (the same name up to case, spaces, dots and hyphens) or in `added`."""

    before: list[str]
    after: list[str]
    added: list[str]


class ImproveProposal(Model):
    """What Luna changed, line by line; unchanged lines are left out. `unused` are the keywords she
    was allowed and didn't work in anywhere. Saves nothing: the page stages the accepted lines."""

    summary: Opt[ImproveSummary] = None
    lines: list[ImproveLine]
    skills: Opt[ImproveSkills] = None
    unused: list[str]
    model: str


class CvLine(Model):
    text: str
    where: str

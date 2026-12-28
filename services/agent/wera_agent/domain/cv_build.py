"""A parsed CV, turned into a master CV with ids WERA assigns (CV-03, CV-04).

The ids are the point of this module. A tailored line is trustworthy because it cites a master
CV id (§8.5), so an id has to be unique and stable. A model is never asked for one: it reads
the CV and this assigns the ids, which means a duplicate cannot happen rather than being caught
later by `put_cv`.

Ids are readable on purpose — `exp-monzo-01` rather than a hash — because they show up in guard
violations and in the "which line did this come from" view, and a person has to be able to
follow them.

Dates get the same treatment. A CV writes them every way there is ("Sept 2024", "09/2024",
"2024-09", "Summer 2024"), and the stored contract wants `YYYY-MM`, or `YYYY` when the CV gives
only a year. Rejecting a whole CV over one badly written date would be a poor trade for the
person who just uploaded it, so what can be read is repaired here and what can't becomes a blank
the person fills in.
"""

import re

from ..schemas.cv import Bullet, Education, Language, Link, MasterCV, Person, Role, Skill, Summary
from ..schemas.llm_outputs import ParsedCv, ParsedRole, ParsedSkill
from .text import slug

MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip

PRESENT = re.compile(r"(?i)^\s*(present|current|now|ongoing|to date)\s*\.?\s*$")
ISO = re.compile(r"^(\d{4})[-/.](\d{1,2})(?:[-/.](\d{1,2}))?$")  # 2024-09, 2024/09, 2024-09-15
SLASH = re.compile(r"^(\d{1,2})[-/.](\d{4})$")  # 09/2024, 09-2024
DAY_FIRST = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$")  # 01/09/2024
YEAR = re.compile(r"^(\d{4})$")
# 6 Dec: "Summer 2025", "Summer of 2025", "Q3 2024" name a year and no month, so they are that year.
SEASON = re.compile(r"(?i)^(?:spring|summer|autumn|fall|winter|q[1-4])(?:\s+of)?[\s,]+(\d{4})$")
# 3 Dec: "Oct 2023 – Jan 2024" in one field. A hyphen only counts with spaces round it, so
# "2024-09" and "Sep-2024" stay one date.
RANGE = re.compile(r"(?i)\s+(?:-|to|until)\s+|\s*[–—]\s*")
# A named month and a year, whatever sits between or around them: "Sept 2024", "Sep-2024",
# "Jan2024", "September, 2024", "1 Sep 2024", "Sep 1st, 2024", "Sep '24".
NAMED = re.compile(r"(?i)^(?:\d{1,2}(?:st|nd|rd|th)?\s+)?([a-z]+)\.?(?:\s*\d{1,2}(?:st|nd|rd|th)?)?[\s,.\-/]*(\d{4}|'\d{2})$")


def _month_named(word: str) -> int:
    word = word.lower()
    return MONTHS.get(word[:4], 0) or MONTHS.get(word[:3], 0) if len(word) >= 3 else 0


def year_month(raw: str | None, *, end: bool = False) -> str | None:
    """`YYYY-MM` from however the CV wrote it, `YYYY` for a year alone, or None when there is
    nothing to read.

    6 Dec: a bare year stays a year. It was padded to January (or December for an end), so
    "2025 to Present" was stored as January 2025 and every export printed a month the person never
    wrote; `domain.dates.ym_bounds` does that padding for arithmetic only. A season or a quarter
    ("Summer 2025", "Q3 2024") is its year, for the same reason: it names no month.

    3 Dec: a CS CV's project failed to save twice because its start came through blank, and the
    blank only showed as "projects.0.start" on save. So more of the ways a CV writes a month are
    read, as long as each has one reading: a full date ("01/09/2024", day first as UK CVs write it,
    unless the first number can't be a month), "1 Sep 2024", "Sep-2024", "September, 2024",
    "Sep '24", and a whole range in one field (its first date for a start, its last for an `end`).
    """
    value = (raw or "").strip().rstrip(".,;")
    if not value or PRESENT.match(value):
        return None
    if len(parts := [p for p in RANGE.split(value) if p.strip()]) > 1:
        return year_month(parts[-1] if end else parts[0], end=end)

    if (m := YEAR.match(value)) or (m := SEASON.match(value)):
        year = int(m.group(1))
        return f"{year:04d}" if 1900 <= year <= 2100 else None
    if m := ISO.match(value):
        year, month = int(m.group(1)), int(m.group(2))
    elif m := SLASH.match(value):
        month, year = int(m.group(1)), int(m.group(2))
    elif m := DAY_FIRST.match(value):
        first, second, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        month = first if second > 12 else second  # "09/25/2024" can only be American
    elif m := NAMED.match(value):
        month = _month_named(m.group(1))
        year = int(m.group(2)) if len(m.group(2)) == 4 else 2000 + int(m.group(2)[1:])
        if not month:
            return None
    else:
        return None

    if not (1 <= month <= 12) or not (1900 <= year <= 2100):
        return None
    return f"{year:04d}-{month:02d}"


def _end(raw: str | None, *, undated: bool = False) -> str:
    """An end date, or `present` — which is what an open-ended role means and what §6.1 stores.

    6 Dec: blank for an `undated` project (no start, no end on the CV). "present" there printed
    "– present" beside a project the person never dated."""
    if not (raw or "").strip() or PRESENT.match(raw or ""):
        return "" if undated and not (raw or "").strip() else "present"
    return year_month(raw, end=True) or ("" if undated else "present")


def _unique(base: str, taken: set[str]) -> str:
    """`base`, or `base-2`, `base-3`… so two roles at the same employer never collide."""
    if base not in taken:
        taken.add(base)
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    taken.add(f"{base}-{n}")
    return f"{base}-{n}"


def _role_id(prefix: str, org: str, index: int, taken: set[str]) -> str:
    """`exp-monzo`, falling back to position when the name slugs to nothing (CJK, symbols)."""
    name = slug(org)[:24].strip("-")
    return _unique(f"{prefix}-{name}" if name else f"{prefix}-{index + 1}", taken)


def _roles(parsed: list[ParsedRole], prefix: str, taken: set[str], *, project: bool = False) -> list[Role]:
    out: list[Role] = []
    for index, role in enumerate(parsed):
        role_id = _role_id(prefix, role.org, index, taken)
        start = year_month(role.start) or ""
        out.append(
            Role(
                id=role_id,
                title=role.title.strip(),
                org=role.org.strip(),
                location=(role.location or "").strip() or None,
                # `start` is required by the contract; an unreadable one becomes a blank the
                # person fills in on the CV page, flagged there rather than guessed at here.
                start=start,
                end=_end(role.end, undated=project and not start),
                bullets=[
                    Bullet(id=f"{role_id}-{n:02d}", text=text.strip(), tags=[])
                    for n, text in enumerate((b for b in role.bullets if b.strip()), start=1)
                ],
            )
        )
    return out


def to_master_cv(parsed: ParsedCv, *, version: int) -> MasterCV:
    """The stored contract, with every id assigned here.

    `version` is the *current* version: this is a proposal, and saving it is what increments
    (CV-03). Nothing here is written to the database.
    """
    taken: set[str] = set()
    experience = _roles(parsed.experience, "exp", taken)
    projects = _roles(parsed.projects, "prj", taken, project=True)

    education: list[Education] = []
    for index, entry in enumerate(parsed.education):
        edu_id = _role_id("edu", entry.institution, index, taken)
        notes = [
            Bullet(id=f"{edu_id}-{n:02d}", text=t.strip(), tags=[])
            for n, t in enumerate((x for x in entry.notes if x.strip()), 1)
        ]
        education.append(
            Education(
                id=edu_id,
                degree=entry.degree.strip(),
                institution=entry.institution.strip(),
                start=year_month(entry.start),
                end=year_month(entry.end, end=True),
                notes=notes or None,
            )
        )

    summary = (parsed.summary or "").strip()
    return MasterCV(
        version=version,
        person=Person(
            name=parsed.name.strip(),
            headline=(parsed.headline or "").strip() or None,
            location=parsed.location.strip(),
            links=[Link(label=x.label.strip(), url=x.url.strip()) for x in parsed.links if x.url.strip()],
        ),
        summary=Summary(id="sum-01", text=summary) if summary else None,
        experience=experience,
        projects=projects,
        education=education,
        **_skills_and_languages(
            _skills(parsed.skills),
            [Language(name=x.name.strip(), level=x.level.strip()) for x in parsed.languages if x.name.strip()],
        ),
    )


def _skills_and_languages(skills: list[Skill], languages: list[Language]) -> dict[str, list]:
    """Skills split inside a bracket put back together, and spoken languages moved out of them
    (3 Dec, `repair_skills`). A no-op for a list that was read whole."""
    from . import cv_extract

    out: list[Skill] = []
    spoken = list(languages)
    seen: set[str] = set()
    for group in cv_extract.rejoin_items([s.name for s in skills]):
        first = skills[group[0]]
        name = cv_extract.tidy_skill(", ".join(skills[i].name.strip() for i in group))
        if not name:
            continue
        if language := cv_extract.spoken_language(name):
            if language.name.casefold() not in {x.name.casefold() for x in spoken}:
                spoken.append(Language(name=language.name, level=language.level))
            continue
        if name.casefold() not in seen:
            seen.add(name.casefold())
            out.append(first.model_copy(update={"name": name}))
    return {"skills": out, "languages": spoken}


def repair_skills(cv: MasterCV) -> MasterCV:
    """3 Dec: a saved CV's skills as an import today would read them — for one read before 1 Dec.

    The law CV's v13 came in as "Legal Research (Lexis+", "Westlaw UK", "Practical Law)", …,
    "English (Native)": split at the commas inside its brackets, with its languages among its
    skills. Those names match nothing a post asks for (a parser looks for "Legal Research", not
    "Legal Research (Lexis+"), so every pack drafted from it reported its skills as gaps. Fragments
    are joined back while a bracket is open, a stub whose pair was lost is trimmed ("PowerPoint)"
    → "PowerPoint"), and a spoken language with its level moves to `languages`. One skill keeps its
    tools in brackets — "Legal Research (Lexis+, Westlaw UK, Practical Law)" — rather than putting
    them in `aliases`, because the export prints a skill's name and never its aliases: the tools
    would leave the page a parser reads. Level and aliases are the first fragment's. Nothing else
    on the CV changes; the caller saves it as a new version.
    """
    return cv.model_copy(update=_skills_and_languages(list(cv.skills), list(cv.languages)))


def _skills(parsed: list[ParsedSkill]) -> list[Skill]:
    """De-duplicated, order kept, each registered as proficient (18 Nov): a skill on a CV is one
    the person claims, and leaving the level unset made an uploaded CV's skills count for nothing
    in the editor. Never "expert" — a guessed expert is a claim the person never made; they can
    raise or lower any of them. 6 Dec: with the CV's own category, when it gave one."""
    seen: set[str] = set()
    out = []
    for skill in parsed:
        clean = skill.name.strip()
        if clean and clean.casefold() not in seen:
            seen.add(clean.casefold())
            group = (skill.group or "").strip().rstrip(":").strip()[:40] or None
            out.append(Skill(name=clean, aliases=None, level="proficient", group=group))
    return out

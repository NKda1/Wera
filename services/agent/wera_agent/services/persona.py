"""The Job Type QA's answers (PRF-07, 1 Dec): loading and saving them, and what they do to a profile.

The answers are the person's own, like where they search: a proposed profile takes its seniority,
work mode and countries from them, and their deal-breakers join its exclusions, all in code. Only the
families, level, contract and industries reach the model, as context for the titles it proposes
(`profile.generate`).

4 Dec (M15): industries guide search and ranking. The model is told them, and `industry_rank` moves a
job at a company in one of them, or whose text reads like one, a little up the order — never its
score, and nothing is ever hidden for its industry.
"""

import re
from functools import lru_cache
from typing import Any

from sqlalchemy.orm import Session

from ..clock import iso
from ..config import industries, industries_file
from ..db.models import JobPreferencesRow
from ..db.session import owned
from ..domain.filters import LEVEL_ACCEPTS
from ..domain.role_family import LABELS
from ..errors import ApiError
from ..schemas.learning import LearnedRank
from ..schemas.persona import FamilyOption, IndustryOption, JobPreferences, PersonaOptions
from ..schemas.profile import SearchProfile

NOT_ANSWERED = "NOT_ANSWERED"

EMPLOYMENT_LABELS = {
    "permanent": "permanent",
    "contract": "contract",
    "graduate": "graduate scheme",
    "internship": "internship",
    "part_time": "part-time",
}


def load(session: Session) -> JobPreferences | None:
    """The account's saved answers, or None when it has none (skipped, or not asked yet)."""
    row = owned(session, JobPreferencesRow)
    return None if row is None else JobPreferences.model_validate(row.data)


def get(session: Session) -> JobPreferences:
    """`GET /persona`: the answers, or `404 NOT_ANSWERED`, which the web app reads as "not answered"."""
    prefs = load(session)
    if prefs is None:
        raise ApiError(404, NOT_ANSWERED, "No job preferences have been saved for this account yet.")
    return prefs


def save(session: Session, prefs: JobPreferences, now: int) -> JobPreferences:
    """`PUT /persona`: replace the answers, stamped with when they were given.

    A country WERA doesn't search can't be added, as on the profile (SRCH-11): it would reach the
    profile through `apply` and be refused there instead, a step later and further from the question.
    One already saved can stay.
    """
    from ..domain.places import country_name, market_countries

    before = load(session)
    kept = set(before.countries) if before is not None else set()
    added = [c for c in prefs.countries if c not in kept and c not in market_countries()]
    if added:
        names = ", ".join(country_name(c) for c in added)
        raise ApiError(
            422,
            "VALIDATION",
            f"WERA searches Europe and North America for now; {names} can't be added.",
            {"countries": f"{names} isn't searched for now: WERA covers Europe, the US and Canada."},
        )
    at = iso(now)
    saved = prefs.model_copy(update={"answered_at": at})
    data = saved.model_dump(mode="json")
    row = owned(session, JobPreferencesRow)
    if row is None:
        session.add(JobPreferencesRow(data=data, updated_at=at))
    else:
        row.data, row.updated_at = data, at
    return saved


def options() -> PersonaOptions:
    """The families and industries the QA offers, labelled as the rest of WERA labels them."""
    return PersonaOptions(
        families=[FamilyOption(key=key, label=label) for key, label in LABELS.items()],
        industries=[IndustryOption(code=code, label=label) for code, label in industries().items()],
    )


def prompt_text(prefs: JobPreferences | None) -> str:
    """What `profile.generate` is told: the kinds of role, level, contract and industry asked for.

    Pay and countries stay out. The model proposes titles and skills; those answers are applied in
    code or stored, and a figure in a prompt is one more thing it could repeat. 4 Dec (M15): the
    industries go in now (they were left out while nothing used them), so the titles it proposes
    lean that way: "Legal" alongside a finance family reads as compliance or legal-finance roles.
    """
    if prefs is None:
        return "none"
    lines: list[str] = []
    if named := [LABELS[f] for f in prefs.families if f != "other"]:
        lines.append("Role families: " + ", ".join(named))
    if prefs.seniority:
        lines.append("Levels: " + ", ".join(prefs.seniority))
    if prefs.employment_types:
        lines.append("Kinds of contract: " + ", ".join(EMPLOYMENT_LABELS[t] for t in prefs.employment_types))
    labels = industries()
    if named_industries := [labels[i] for i in prefs.industries if i in labels]:
        lines.append("Industries: " + ", ".join(named_industries))
    return "\n".join(lines) or "none"


# 4 Dec (M15): how far a job in the person's industries moves up, on the 0–10 order only. Small on
# purpose: it breaks near-ties toward their industries and never lifts a weak match over a strong one.
INDUSTRY_BOOST = 0.3
# A description has to name an industry this many different ways to count; one word ("cloud",
# "legal") turns up in almost any advert. A hit in the title or company name counts alone.
DESCRIPTION_HITS = 2


def _pattern(words: list[str]) -> re.Pattern[str] | None:
    """Whole words or phrases, any case, a plural "s" allowed; longest first so a phrase wins."""
    words = sorted({w.strip().lower() for w in words if w.strip()}, key=len, reverse=True)
    if not words:
        return None
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w) for w in words) + r")s?(?!\w)", re.IGNORECASE)


@lru_cache
def _matchers() -> tuple[dict[str, re.Pattern[str]], re.Pattern[str] | None]:
    """Each industry's pattern, and the boilerplate taken out first (`ignore` in the file)."""
    file = industries_file()
    patterns = {i.id: p for i in file.industries if (p := _pattern(i.words)) is not None}
    return patterns, _pattern(file.ignore)


def _hits(pattern: re.Pattern[str], text: str) -> set[str]:
    return {m.group(0).lower().rstrip("s") for m in pattern.finditer(text)}


def text_industries(job: Any, chosen: list[str]) -> list[str]:
    """Which of `chosen` a job's own text reads like: a word in its title or company name, or
    `DESCRIPTION_HITS` different ones in its description, after benefits boilerplate is removed."""
    patterns, ignore = _matchers()
    head = f"{job.title} {job.company or ''}"
    body = job.description_md or ""
    if ignore is not None:
        head, body = ignore.sub(" ", head), ignore.sub(" ", body)
    out: list[str] = []
    for industry in chosen:
        p = patterns.get(industry)
        if p is not None and (p.search(head) or len(_hits(p, body)) >= DESCRIPTION_HITS):
            out.append(industry)
    return out


def industry_rank(job: Any, chosen: list[str], company: list[str] | None = None) -> LearnedRank | None:
    """4 Dec (M15): the nudge for a job in the person's industries, and the reason shown, or None.

    In one when its company is tagged with it (`company`, from `companies.industries_of_jobs`) or its
    text reads like it (`text_industries`). The adjustment is for the order only, like MATCH-12's:
    `fit.total` is never touched, and a job in none of them is neither moved down nor hidden.
    """
    if not chosen:
        return None
    tagged = set(company or ())
    from_text = set(text_industries(job, [i for i in chosen if i not in tagged]))
    matched = [i for i in chosen if i in tagged or i in from_text]
    if not matched:
        return None
    labels = industries()
    return LearnedRank(adjustment=INDUSTRY_BOOST, reason="In your industries: " + ", ".join(labels.get(i, i) for i in matched))


def apply(proposed: SearchProfile, prefs: JobPreferences | None) -> SearchProfile:
    """The answers over a proposed profile, in code: they are the person's word, not the model's.

    Seniority, work mode and countries replace the proposal's when answered. Deal-breakers join the
    exclusions once each, whatever their case; `exclude` has no cap of its own, and the QA's 15
    bound what this adds. An unanswered question leaves the proposal as it was.
    """
    if prefs is None:
        return proposed
    update: dict = {}
    exclude = list(proposed.exclude)
    if prefs.seniority:
        update["seniority"] = list(prefs.seniority)
        # A level they asked for can't also be a word the proposal hides: the model excludes
        # "Senior" for a graduate's CV, and the filter would then hide every senior post they want.
        allowed = {word for level in prefs.seniority for word in LEVEL_ACCEPTS.get(level, ())}
        if allowed:
            exclude = [t for t in exclude if t.casefold() not in allowed]
            update["exclude"] = exclude
    if prefs.remote is not None:
        update["remote"] = prefs.remote
    if prefs.countries:
        update["countries"] = list(prefs.countries)
    if prefs.deal_breakers:
        have = {t.casefold() for t in exclude}
        for term in prefs.deal_breakers:
            if term.casefold() not in have:
                exclude.append(term)
                have.add(term.casefold())
        update["exclude"] = exclude
    return proposed.model_copy(update=update) if update else proposed

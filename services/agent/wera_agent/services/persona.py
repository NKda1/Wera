"""The Job Type QA's answers (PRF-07, 1 Dec): loading and saving them, and what they do to a profile.

The answers are the person's own, like where they search: a proposed profile takes its seniority,
work mode and countries from them, and their deal-breakers join its exclusions, all in code. Only the
family and level reach the model, as context for the titles it proposes (`profile.generate`).
"""

from sqlalchemy.orm import Session

from ..clock import iso
from ..config import industries
from ..db.models import JobPreferencesRow
from ..db.session import owned
from ..domain.filters import LEVEL_ACCEPTS
from ..domain.role_family import LABELS
from ..errors import ApiError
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
    """What `profile.generate` is told: the kind of role and level asked for, and nothing else.

    Pay, industries and countries stay out. The model proposes titles and skills; those answers are
    applied in code or stored, and a figure in a prompt is one more thing it could repeat.
    """
    if prefs is None:
        return "none"
    lines: list[str] = []
    if prefs.family and prefs.family != "other":
        lines.append(f"Role family: {LABELS[prefs.family]}")
    if prefs.seniority:
        lines.append("Levels: " + ", ".join(prefs.seniority))
    if prefs.employment_types:
        lines.append("Kinds of contract: " + ", ".join(EMPLOYMENT_LABELS[t] for t in prefs.employment_types))
    return "\n".join(lines) or "none"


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

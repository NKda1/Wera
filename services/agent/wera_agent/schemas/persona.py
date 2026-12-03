"""Job preferences: the answers to the Job Type QA, the first step of onboarding (PRF-07, 1 Dec).

What kind of job a person wants, asked before anything is read from their CV: a CV says what someone
can do, not what they want next, and a new account's first profile used to be built from the CV
alone. Every field is optional, so a question can be skipped; an empty list and a null both mean
"not answered", never "none of these".

The answers lean the profile WERA proposes (`Store.generate_profile`): the family and level steer
the titles the model proposes, and the seniority, work mode, countries and deal-breakers are applied
in code. One row per account (`job_preferences`, migration 0023).
"""

from typing import Annotated, Literal

from pydantic import field_validator

from .base import Model, check, count, fail
from .profile import Countries, RemotePreference, Seniority, Term, upper_countries

# The role families of `domain.role_family.FAMILIES`, and `other`. Spelled out rather than read from
# there so the web app gets them as a type; `tests/test_persona.py` keeps the two lists in step.
type RoleFamily = Literal[
    "quantitative",
    "data",
    "software",
    "finance",
    "consulting",
    "legal",
    "marketing",
    "sales",
    "operations",
    "engineering",
    "health",
    "other",
]
type EmploymentType = Literal["permanent", "contract", "graduate", "internship", "part_time"]
# No salary question (removed 1 Dec, the user's call): nothing in retrieval or filtering reads a
# floor, so asking for one promised something WERA doesn't do.

# A deal-breaker is a title word, like the profile's `exclude` it is merged into. The cap keeps a
# list that reads as a few words, not a pasted paragraph.
MAX_DEAL_BREAKERS = 15
MAX_TERM_CHARS = 60
DealBreaker = Annotated[
    Term, check(lambda v: len(v) <= MAX_TERM_CHARS, "too_long", f"Keep each one to {MAX_TERM_CHARS} characters")
]


def _unique[T](values: list[T]) -> list[T]:
    """In the order given, each once."""
    out: list[T] = []
    for v in values:
        if v not in out:
            out.append(v)
    return out


class JobPreferences(Model):
    """What kind of job the person wants (PRF-07). `answered_at` is set when it is saved."""

    family: RoleFamily | None = None
    employment_types: list[EmploymentType] = []
    seniority: list[Seniority] = []
    remote: RemotePreference | None = None
    # NACE Rev. 2 section letters from `config/industries.yaml`, the tags companies carry (ATS-05).
    industries: list[str] = []
    deal_breakers: Annotated[
        list[DealBreaker], count(0, MAX_DEAL_BREAKERS, "", f"Use at most {MAX_DEAL_BREAKERS} deal-breakers")
    ] = []
    countries: Countries = []
    relocate: bool | None = None
    answered_at: str | None = None

    @field_validator("employment_types", "seniority")
    @classmethod
    def _once_each(cls, v: list[str]) -> list[str]:
        return _unique(v)

    @field_validator("industries")
    @classmethod
    def _known_industries(cls, v: list[str]) -> list[str]:
        """Only a section `config/industries.yaml` lists: a company is tagged with nothing else."""
        from ..config import industries

        known = industries()
        codes = _unique([c.strip().upper() for c in v if c.strip()])
        unknown = [c for c in codes if c not in known]
        if unknown:
            raise fail("industries", f"Not an industry WERA knows: {', '.join(unknown)}")
        return codes

    @field_validator("deal_breakers")
    @classmethod
    def _deal_breakers(cls, v: list[str]) -> list[str]:
        """Trimmed, and each once whatever its case: "Sales" and "sales" are one word to hide."""
        out: list[str] = []
        for term in v:
            term = " ".join(term.split())
            if term and term.casefold() not in {t.casefold() for t in out}:
                out.append(term)
        return out

    @field_validator("countries")
    @classmethod
    def _upper(cls, v: list[str]) -> list[str]:
        return upper_countries(v)


class FamilyOption(Model):
    key: RoleFamily
    label: str


class IndustryOption(Model):
    code: str
    label: str


class PersonaOptions(Model):
    """What the Job Type QA offers: the role families and the industries, with their labels. Read
    from the agent so the form can't drift from what it validates against."""

    families: list[FamilyOption]
    industries: list[IndustryOption]

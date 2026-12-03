"""Search profile (SPEC §6.2) with the PRF-03 limits; messages name the field."""

from typing import Annotated, Literal

from pydantic import field_validator

from .base import Model, count, fail, required

# The levels a search can ask for. The three above `mid` exist so `filters.too_senior` has
# something to honour: before they did, every level in this list was below every word the filter
# hides, so the setting could not widen a search even in principle.
type Seniority = Literal["intern", "graduate", "junior", "entry", "mid", "senior", "lead", "principal"]
# How recent a posting must be. 21 days at most (SRCH-24): a board's month-old posting has usually
# been filled or is about to be, and the search spent credits finding it. A profile saved with the
# old "30d" reads as "21d" (`SearchProfile._recency`), so no stored row needs rewriting.
type Recency = Literal["24h", "7d", "21d"]
# Whether a job may be remote. A plain alias (1 Dec) so the job preferences (`persona.py`) ask with
# the same values the profile saves, without changing how the profile's contract reads.
RemotePreference = Literal["any", "remote_only", "no_remote"]
Term = Annotated[str, required("This can't be empty")]

# ISO 3166-1 alpha-2. Upper-cased on the way in so "gb" and "GB" are the same country.
Country = Annotated[str, required("Pick a country")]
MAX_COUNTRIES = 8
# The profile's countries and the job preferences' (1 Dec) are one type, with one limit.
Countries = Annotated[
    list[Country], count(0, MAX_COUNTRIES, "Pick a country or leave it empty", f"Use at most {MAX_COUNTRIES} countries")
]


def upper_countries(v: list[str]) -> list[str]:
    """Country codes upper-cased and de-duplicated, in the order given."""
    seen: list[str] = []
    for code in v:
        code = code.strip().upper()
        if code and code not in seen:
            seen.append(code)
    return seen


class ProfileChannels(Model):
    board_search: bool
    inbox: bool
    watchlist: bool


MAX_TITLES = 12


class SearchProfile(Model):
    # 12, not 8 (20 Nov): a profile generated from the CV fills all 8, and the titles WERA keeps
    # nearly matching ("Private Equity Associate" for a finance CV) had nowhere to go.
    titles: Annotated[list[Term], count(1, MAX_TITLES, "Add at least 1 target title", f"Use at most {MAX_TITLES} target titles")]
    skills: Annotated[list[Term], count(1, 15, "Add at least 1 skill", "Use at most 15 skills")]
    # No lower bound any more: `countries` carries "where", and a profile that wants every city
    # in a country shouldn't have to invent one to list.
    locations: Annotated[list[Term], count(0, 8, "Add a location or leave it empty", "Use at most 8 locations")]
    # SRCH-11: where the person is looking for work, as countries. This is what decides which
    # boards are searched — most are national, so asking a UK graduate board about Berlin spends
    # credits it cannot answer. `locations` narrows *within* these to particular cities.
    #
    # Empty means "no country restriction", which is what every profile written before this
    # field existed means. That keeps old rows readable with no migration, and it fails open: a
    # profile with no countries searches every reviewed board, rather than none.
    countries: Countries = []
    # What a city in `locations` does to its country (16 Nov), picked before each search. `first`
    # searches the cities first and the rest of the country after, and hides nothing in that
    # country; `only` keeps the country to the cities named in it. A profile saved before the
    # choice existed reads as `first`, the wider of the two.
    city_scope: Literal["first", "only"] = "first"
    remote: RemotePreference
    seniority: list[Seniority]
    exclude: list[Term]  # title terms
    sites: list[Term]  # domains enabled in config/sites.yaml
    recency: Recency
    channels: ProfileChannels
    generated_from_cv_version: int
    updated_at: str

    @field_validator("recency", mode="before")
    @classmethod
    def _recency(cls, v: object) -> object:
        return "21d" if v == "30d" else v

    @field_validator("countries")
    @classmethod
    def _upper(cls, v: list[str]) -> list[str]:
        """Stored upper-case so a country can be compared without everyone remembering to."""
        return upper_countries(v)

    @field_validator("channels")
    @classmethod
    def _one_channel(cls, v: ProfileChannels) -> ProfileChannels:
        if not (v.board_search or v.inbox or v.watchlist):
            raise fail("channels", "Turn on at least one channel")
        return v

    def targets_anywhere(self) -> bool:
        """No country named, so no board is ruled out on geography."""
        return not self.countries


class WhereChange(Model):
    """What saving a new "where" did to the jobs already found (16 Nov): the list responds at once,
    rather than at the next search. `shown` came back from hiding; `hidden` are hidden now."""

    shown: int
    hidden: int


class SavedProfile(SearchProfile):
    """`PUT /profile`'s answer: the profile, and what it changed on the list when "where" moved."""

    refiltered: WhereChange | None = None

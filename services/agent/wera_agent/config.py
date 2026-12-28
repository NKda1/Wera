"""config/*.yaml, loaded into Pydantic models (SPEC §9.2)."""

import re
from datetime import date
from functools import lru_cache, wraps
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from .http import is_denied
from .paths import CONFIG_DIR

if TYPE_CHECKING:
    from .schemas.profile import SearchProfile

# `select` is the fourth tier, for structured selection: a task that chooses between things the
# CV already says, and returns ids rather than prose. Split out from `writing` because the two
# want opposite models — selection is a short, cheap, near-deterministic call, while prose is
# where reliability is worth paying for, and one tier could not be both.
# `optimise` (22 Nov, ATSC-10) is the CV-for-ATS optimiser's own tier, so its model can be A/B'd
# and changed without moving any other task.
# `summary` (3 Dec) is the Upskills page's AI summary (`upskills.summary`): a short written answer
# over numbers code has already worked out, on its own model. Like `optimise`, not in Settings.
# `extract` (9 Dec) is `keywords.extract` alone, on a model with fast hosts: on qwen3.7-flash (one
# host, Alibaba) it was the slowest call a scored job waited on. Like `optimise`, not in Settings.
type Tier = Literal["fast", "select", "scoring", "writing", "optimise", "summary", "extract"]
type Effort = Literal["off", "low", "on"]


type Region = Literal["europe", "north_america", "apac", "global"]


class Site(BaseModel):
    """A board WERA may search, and where its jobs actually are (SRCH-11).

    `countries` is the point of this model. Most boards are national — Gradcracker is UK
    graduate schemes, Built In London is one city — so searching all of them for a job in Berlin
    spends credits on boards that structurally cannot answer. The profile picks countries and
    the enabled set follows, instead of a person hand-picking domains and having to know which
    serves where.
    """

    domain: str
    name: str
    terms_reviewed_on: date | None = None
    # ISO 3166-1 alpha-2, upper case. Empty means "no country claim", which is treated as
    # serving everywhere: a site that hasn't been tagged yet should not silently disappear from
    # every search, because that failure looks exactly like a board that stopped working.
    countries: list[str] = []
    region: Region = "global"
    # SRCH-12, mirroring `Company`'s vocabulary so the two kinds of discovery read alike: set
    # when WERA found this board itself. An entry without it was added by hand.
    discovered_on: date | None = None
    matched: str | None = None  # the target title whose search turned this board up
    # The person said no. Never proposed again, and never searched even if a review date somehow
    # appears — a decline is a decision, not a postponement.
    declined_on: date | None = None
    # SPEC §9.2, from the free robots.txt check at discovery. `None` means "not checked", which
    # the approval card says out loud rather than implying a clean bill of health.
    robots_ok: bool | None = None
    # Up to two URLs the host matched on, so reviewing a proposal means looking at real postings
    # rather than taking WERA's word that this is a job board.
    examples: list[str] = []
    # ISO 639-1 codes for the languages the board's postings are written in. What the Strategist
    # localises search terms for (`nodes.strategist`): asking a German board for "Software
    # Engineer" finds the English-language minority of its postings and misses the rest. Empty
    # means "not recorded", which is searched in the profile's own titles, as before.
    languages: list[str] = []
    # The fields of work a board specialises in ("software", "law", "accounting", "graduate").
    # Empty is a general board. Lets the Strategist rank a legal board above a graduate board for
    # a trainee solicitor, from facts in this file rather than from what a model remembers.
    sectors: list[str] = []
    # SRCH-21: the path of one posting on this board, as a regular expression — what
    # `sources.postings.classify` calls a posting here, so a results page, a category or a company
    # profile is never read as a job. Taken from real URLs in the database, not guessed. Empty
    # leaves the board to the generic rule, which wants an id in the path.
    posting_pattern: str | None = None

    @field_validator("posting_pattern")
    @classmethod
    def _posting_pattern(cls, v: str | None) -> str | None:
        if v is None:
            return None
        try:
            re.compile(v)
        except re.error as exc:
            raise ValueError(f"posting_pattern isn't a regular expression WERA can read ({exc})") from None
        return v

    @property
    def posting_segment(self) -> str | None:
        """The first path segment every posting on this board sits under ("job", "hub",
        "graduate-jobs"), read off `posting_pattern`. None when the pattern doesn't start with one.

        What lets a `site:` search ask for postings only (`inurl:`): Google's index of a board is
        mostly its own search and category pages, which can't be read as jobs."""
        if not self.posting_pattern:
            return None
        found = re.match(r"\^?/([A-Za-z0-9_-]+)(?:/|$)", self.posting_pattern)
        return found.group(1) if found else None

    @property
    def reviewed(self) -> bool:
        """SRCH-04: searchable only once a human recorded that they read the terms."""
        return self.terms_reviewed_on is not None and self.declined_on is None

    @property
    def manual(self) -> bool:
        """Added by a person rather than found by WERA."""
        return self.discovered_on is None

    @property
    def proposed(self) -> bool:
        """Found by WERA and still waiting on a decision."""
        return self.discovered_on is not None and self.terms_reviewed_on is None and self.declined_on is None

    def serves(self, countries: list[str]) -> bool:
        """Whether this board is worth asking about jobs in any of these countries."""
        if not self.countries or not countries:
            return True
        mine = {c.strip().upper() for c in self.countries}
        return any(c.strip().upper() in mine for c in countries)


def usable_sites(profile: "SearchProfile", sites: list[Site]) -> list[Site]:
    """The boards this search may actually ask (SRCH-03/04/11).

    Three gates, in order of how non-negotiable they are: LinkedIn is never searched whatever
    anything says; a site's terms must have been reviewed; and the board has to serve somewhere
    the person is looking. A profile naming no countries passes the last gate for everything, which
    is what keeps a profile written before SRCH-11 working.
    """
    return [
        s
        for s in sites
        if not is_denied(f"https://{s.domain}/") and s.reviewed and s.domain in profile.sites and s.serves(profile.countries)
    ]


class SitesFile(BaseModel):
    """config/sites.yaml. Partly written by WERA (SRCH-12), so it has its own model.

    Site discovery is **append-only**: it never removes or reorders an entry, and simply stops
    proposing once the file reaches `max_sites`. `Company` needs a `pinned` flag because ATS-05
    *drops* entries to respect its cap; not having to do that here deletes the whole class of
    "discovery ate my board" bugs.
    """

    # Counts entries nobody has declined. A ceiling on the review queue as much as on the file:
    # two proposals a week is already about as many as anyone reviews.
    max_sites: int = 12
    discover_every_days: int = 7
    sites: list[Site] = []


class Sender(BaseModel):
    """An email sender WERA will read alerts from (MAIL-03)."""

    domain: str
    parser: Literal["linkedin", "indeed", "generic"]
    enabled: bool = True


class Company(BaseModel):
    """An employer whose public ATS feed WERA watches (ATS-01).

    The watchlist lives in Postgres (`services.companies`, migration 0021). This is the shape a
    watched board travels in, and the shape a hand-pinned entry in `companies.yaml` is read as.
    """

    name: str
    # 8 Dec (M33): Pinpoint, Gem and Polymer (documented public APIs). Each token is the one its feed URL
    # takes. 14 Dec: Workday, Rippling, Breezy and Manatal removed (their terms don't allow commercial use).
    vendor: Literal[
        "greenhouse", "lever", "ashby", "recruitee", "personio", "workable", "smartrecruiters", "teamtailor", "bamboohr",
        "pinpoint", "gem", "polymer",
    ]  # fmt: skip
    token: str
    enabled: bool = True
    # ATS-05: set when WERA found this board itself, by searching for the watch titles.
    discovered_on: date | None = None
    matched: str | None = None  # the watch title whose search turned this board up
    pinned: bool = False  # keep this one whatever discovery finds

    @property
    def board(self) -> str:
        return f"{self.vendor}:{self.token}"


class Organisation(BaseModel):
    """An international organisation whose own vacancy system WERA reads (SRCH-34).

    Read on the daily watchlist run, like an employer's ATS board: the organisation publishing
    its own vacancies, over the same calls its public careers page makes. Gated like a board in
    sites.yaml — `terms_reviewed_on` is a person's record that they read its terms, and an
    organisation without one is listed and never fetched.
    """

    id: str  # short and stable, part of every job's identity: "un", "who", "wipo"
    name: str  # as the job card names the employer: "United Nations", "WHO"
    platform: Literal["un_careers", "taleo", "workday", "successfactors"]
    host: str
    # Taleo: the career section in its paths (`ex`) and its portal number. Workday: the tenant
    # and site in `/wday/cxs/<tenant>/<site>/jobs`.
    section: str | None = None
    portal: str | None = None
    tenant: str | None = None
    site: str | None = None
    terms_reviewed_on: date | None = None
    enabled: bool = True

    @property
    def reviewed(self) -> bool:
        return self.terms_reviewed_on is not None


class OrganisationsFile(BaseModel):
    """config/organisations.yaml."""

    # Full postings read a run, across every organisation, newest first. Listing them is one
    # request an organisation; each posting's own text is one more.
    max_details: int = 40
    organisations: list[Organisation] = []


class CompaniesFile(BaseModel):
    """config/companies.yaml: the watchlist's settings, and an optional seed of hand-pinned boards.

    The watchlist itself is the `companies` and `account_watches` tables (migration 0021), and
    discovery writes there. A board listed here with no `discovered_on`, or with `pinned: true`,
    is imported for the account as a manual entry, which is never retired (ATS-05).
    """

    # The kinds of job to look for boards hiring for. Empty means "use the search profile's
    # target titles", which is what most people want and what keeps the two from drifting.
    watch_titles: list[str] = []
    # A cap on how many discovered boards one account watches, because every watched board is a
    # feed fetched on the daily run. The boards themselves are shared, so the cap is per account.
    max_companies: int = 60
    # How often discovery searches for new boards. Boards don't appear daily and each search
    # costs Firecrawl credits, so weekly is the default. Platform-wide: one pass serves every
    # account (`atsDiscoveredAt` is a platform key).
    discover_every_days: int = 7
    # ATS-05: a board is retired after this many failed fetches in a row. Manual and pinned boards
    # are never retired, whatever their failures.
    retire_after_failures: int = 3
    companies: list[Company] = []


class IndustrySection(BaseModel):
    """One NACE Rev. 2 section: its letter, and the label a person reads (config/industries.yaml).

    4 Dec (M15): `industries` are the ids it maps to — how a company tagged with the letter matches a
    person's industries, and how a QA answer saved as letters before 4 Dec is read.
    """

    code: str = Field(pattern=r"^[A-U]$")
    label: str
    industries: list[str] = []


class Industry(BaseModel):
    """4 Dec (M15): one industry the Job Type QA offers: its id, its label, and the words a job's text
    is matched on (config/industries.yaml)."""

    id: str = Field(pattern=r"^[a-z]+(-[a-z]+)*$")
    label: str
    words: list[str] = []


class IndustriesFile(BaseModel):
    industries: list[Industry] = []
    ignore: list[str] = []
    sections: list[IndustrySection] = []


class Models(BaseModel):
    fast: str
    select: str
    scoring: str
    writing: str
    # ATSC-10. Not in Settings: it follows config/wera.yaml, whose default the A/B chooses.
    optimise: str = "qwen/qwen3.7-flash"
    # 3 Dec, the Upskills AI summary. Not in Settings either: it follows config/wera.yaml.
    summary: str = "openai/gpt-6-luna"
    # 9 Dec, `keywords.extract`. Not in Settings: it follows config/wera.yaml.
    extract: str = "google/gemini-2.5-flash-lite"


class Weights(BaseModel):
    core: float
    adjacent: float
    experience: float
    eligibility: float
    freshness: float


class Price(BaseModel):
    """USD per million tokens."""

    input: float = Field(alias="in")
    output: float = Field(alias="out")


class ProviderRouting(BaseModel):
    """7 Dec (M29): the OpenRouter hosts to try first for one model, best first (`providers` in
    config/wera.yaml). Sent as OpenRouter's `provider.order`; with `allow_fallbacks` any other host
    may still answer when these can't, so a routed model is never less available than before."""

    order: list[str] = []
    allow_fallbacks: bool = True


class Task(BaseModel):
    """One row of the SPEC §9.3 task table."""

    tier: Tier
    max_tokens: int
    reasoning: Effort


class SurfaceConfig(BaseModel):
    """SRCH-26: how many jobs one search puts in front of the person.

    A search stops reading postings once `max` are scored, and if fewer than `min` are, it goes on
    to the Strategist's next tier of queries until it reaches `min` or a cap. What it found and
    didn't read waits in the queue for "Find more". Small on purpose: a shortlist someone reads
    end to end beats forty jobs they skim. 20, up from 12 (20 Nov): a search found 140 postings
    that passed every filter and showed 12, and the person asked for more of what was found. The
    day's scoring cap (`max_scored_per_day`) still bounds what that costs.
    """

    min: int = 8
    max: int = 20
    # MATCH-01 (19 Nov): a job scored under this is hidden, not listed at the bottom — on 18 Nov,
    # 30 of the 59 on the list scored under 5. Only jobs above it count towards `min`. 0 is off.
    min_fit: float = 4.0


class RotationConfig(BaseModel):
    """SRCH-20 (21 Nov): how a search asks something new, inside the same Serper cap.

    The plan is made once per CV, profile and model, so every search sent the same 73 queries in
    the same order, and Serper's answers are shared for hours: on 20 Nov a second search the same
    day found its postings "already saved". Each planned search now carries other phrasings of
    itself (`strategist.queries`), and the searches sent are remembered in Redis per pool
    (`sources.rotation`, `wera:asked:<pool>`). One sent in the last `skip_days` is not sent again:
    its next page goes instead while its pages keep finding postings, else its next phrasing.
    """

    # A search asked in this many days is not asked again; after it, Google's page 1 has moved on.
    skip_days: float = 3
    # How long a search sent is remembered (the Redis key's TTL), refreshed by every search.
    memory_days: int = 7
    # The deepest page of Google's results a search is followed to.
    max_page: int = 3
    # Other phrasings each planned search carries, besides its own.
    variants: int = 6


class SourceShareConfig(BaseModel):
    """SRCH-26: how a search's reads are shared between its places.

    The best match is read first, within soft floors: each ticked country gets about `surface.max
    ÷ countries` of the reads, and (23 Nov) each source with leads about `floor_share` of them
    shared out evenly; each gives its share up rather than leave a slot empty. No ceilings. The per-source
    ceiling (18 Nov) and the agency caps (19 Nov) went on 20 Nov, at the person's word: "one site
    could actually contain a lot of quality jobs". Reposts of one job are caught by `dedupe`, weak
    jobs by the fit bar (`surface.min_fit`).
    """

    # Firecrawl's search, asked instead of Serper when Serper's day is spent or it is failing, at
    # most this many a search (each costs `SEARCH_CREDITS`, inside the run's credit cap).
    firecrawl_searches: int = 6
    # 23 Nov, the user: each source with leads in the pool (Google, and each job API) is guaranteed
    # a floor of a search's reads — this share of them, shared out evenly, at least one each — and
    # the rest go to the best match from anywhere. No ceilings. 0 turns the floors off.
    floor_share: float = Field(default=0.5, ge=0, le=1)


class HuntConfig(BaseModel):
    """SRCH-22 (21 Nov): the hunter, which reads a search's pages of jobs for their postings
    (`sources.hunt`). On 20 Nov a search's 319 results held 41 postings and 13 results pages, and
    reading 8 of those over plain HTTP, 15 links each, found nothing: 7 were drawn by JavaScript,
    5 refused, 1 robots.txt disallowed. These are the hunter's bounds, all per search."""

    # Results and category pages read for their links (was 8, `LISTINGS_PER_RUN`).
    listings_per_search: int = 40
    # Posting links taken from one listing, its next pages included (was 15).
    links_per_listing: int = 50
    # "Next page" links followed from a listing, after the listing itself.
    next_pages: int = 2
    # Listings rendered by Firecrawl (`formats: links`, 1 credit each) because plain HTTP got a
    # 200 with no posting links on it: a JavaScript shell. Inside the run's credit cap as well.
    firecrawl_per_search: int = 30
    # Pages read at once (H4). Each host's pages are still read one after another, so a refusal
    # stops that host before a second request goes to it.
    workers: int = 4


class UpskillsConfig(BaseModel):
    """UPSK-06 (20 Nov): the jobs a CV nearly matched, read for what they ask.

    A near miss is a lead or a saved job the title rule dropped — not an excluded word, not too
    senior — whose CV similarity (`prefilter.lead_ranker`) is at least `near_miss_min_similarity`.
    The best `near_miss_per_search` of them a search have their keywords extracted (fast tier,
    about $0.0001 each); Upskills counts each at `near_miss_weight` of a scored job. 0 turns it off.
    """

    near_miss_per_search: int = 40
    # From the 20 Nov finance leads: above 0.70 the title drops are finance's next door (summer
    # analysts, quant, credit and restructuring analysts); below it, operations and IT analysts and
    # a business teacher. About 75 of a search's 374 title drops clear it.
    near_miss_min_similarity: float = 0.70
    near_miss_weight: float = 0.5
    # Extractions at once: each is a short fast-tier call. 1 on SQLite, whatever this says.
    near_miss_workers: int = 6
    # UPSK-08 (22 Nov): gap terms the Upskills analyst labels in its one call a search, those not
    # labelled for this CV version yet (`services.upskills_analyst`). 0 turns it off.
    analyst_terms: int = 40


class CompanyBriefConfig(BaseModel):
    """18 Nov: "Learn about the company" on the review screen. One About page per click, read with
    plain HTTP after robots.txt says yes — never Firecrawl, never LinkedIn. A company's own site
    isn't a job board, so the terms review in SPEC §11.3 doesn't apply to it; this switch does."""

    enabled: bool = True
    # The Serper searches a brief may spend finding the company's site, when the job's links
    # don't name it. One is enough: the first result that isn't a board or a directory.
    serper_queries: int = 1
    # How much of the page the brief reads: About pages are short, and the rest is navigation.
    max_chars: int = 4000


class LettersConfig(BaseModel):
    """LTR-01 (20 Nov): how a cover letter is written.

    `paragraphs` writes each of the four paragraphs in its own `letter.paragraph` call, from a
    plan made in code, and writes a paragraph the guard fails again rather than cutting it.
    `single` is the one `letter.write` call that wrote every letter before, kept for rollback and
    for comparing the two (`python -m wera_agent.evaluate letters`).
    """

    mode: Literal["paragraphs", "single"] = "paragraphs"
    # Paragraph calls in flight at once, on Postgres. SQLite runs them one after another in the
    # caller's session, as `scoring_workers` does: it has one write lock to share.
    workers: int = 4


class OptimiseConfig(BaseModel):
    """ATSC-10 (22 Nov): the CV-for-ATS optimiser's caps (`nodes.ats_optimise`). A round is one
    measure, one `cv.optimise` call and one measure again; it stops at `max_rounds`, at
    `max_calls`, or at a round that raised the score by less than `min_gain` points."""

    max_rounds: int = 2
    min_gain: float = 1
    max_targets: int = 5
    max_calls: int = 2


class MarketsConfig(BaseModel):
    """SRCH-11 (17 Nov): the regions WERA searches for now. A country outside them stays in a
    profile that already has it, but no search goes there and the picker doesn't offer it.
    North America is the US and Canada."""

    regions: list[str] = ["europe", "north_america"]


class SearchProgress(BaseModel):
    """UX-01: how a board search's bar is shared between its steps, as fractions of the whole.

    Measured on run-92 (16 Nov, 184 s): Google's searches took 75 s (41%), the job APIs about a
    second plus their originals' searches, and reading and scoring the rest. Planning is a model
    call when the plan is stale — 10–35 s — and nothing when it isn't. What is left over after
    these is the closing sweep.
    """

    planning: float = 0.08
    apis: float = 0.07
    searching: float = 0.30
    reading: float = 0.52  # reading and scoring, which take turns until 8–12 are found


class CrawlCacheConfig(BaseModel):
    """SRCH-10: how long WERA may answer a crawl from what the last run already paid for.

    Minutes rather than hours because the two windows are measured against different things —
    one against a person's attention span, the other against a job ad's shelf life — and
    rounding both to hours hid how differently they behave.
    """

    enabled: bool = True
    # A search filtered to "posted this week" shifts through the day, so this is the short one:
    # six hours means clicking Search twice in an afternoon is free, while tomorrow starts fresh.
    # Deliberately shorter than the card window — a stale *search* hides jobs that exist, which
    # is the one failure a job hunt can't tolerate.
    search_minutes: int = 360
    # A job ad's text doesn't change after it's posted, and a page is 5 credits against a
    # search's 2. Two days rather than one because runs are manual and therefore irregular: at
    # 24h a Monday-then-Tuesday pair would hit or miss on the hour it happened to be clicked.
    card_minutes: int = 2880
    # A page WERA read and found no job on. The same two days, and for the same reason — this is
    # the entry that stops a permanently-unparseable page being re-read at 5 credits every run.
    # A board that starts working again produces *new* URLs, which have no entry here, so a long
    # window costs nothing in missed jobs.
    unreadable_minutes: int = 2880
    # A card payload is a whole job description. 500 of those is already tens of megabytes for a
    # table that is explicitly disposable, so the ceiling is a count, enforced by `prune`.
    max_entries: int = 500
    # Nothing bigger than this is cached at all. One pathological page shouldn't be able to put
    # a megabyte of boilerplate in front of the 499 entries that would have earned their place.
    max_payload_bytes: int = 200_000


class LifecycleConfig(BaseModel):
    """SRCH-13 / NORM-07: how the free lifecycle sweep is bounded.

    All three are about politeness rather than money — the sweep spends no Firecrawl credits —
    so the caps exist so a database with thousands of jobs doesn't fire thousands of requests at
    one board at 07:00.
    """

    # One fetch per employer, so this bounds employers, not jobs: thirty jobs at one board is one
    # request. Worth more than it looks — a feed answer is positive evidence *and* an exact date.
    max_boards_per_sweep: int = 40
    # Plain HTTP, one per posting no feed can speak for. The expensive-in-wall-clock half.
    max_http_checks: int = 150
    # NORM-07's window. Read against `max(last_seen, last_confirmed_at)`, never `last_seen` alone.
    archive_after_days: int = 30
    # 13 Dec (M37): the 07:20 sweep reads a job's corpus posting (`postings.closed_at`) instead of
    # fetching its board, for the boards the crawler read in the last `crawler.refresh.max_hours`.
    # Off until the crawler runs: without it the corpus is only as fresh as the last watchlist run.
    from_corpus: bool = False


class BreakerConfig(BaseModel):
    """SRCH-33: when a provider that keeps failing is left alone for a while, by every caller."""

    # This many failures (a rate limit, a server error, a timeout — each after its own retries)
    # inside the window opens the breaker. A 429 opens it at once: the provider said "stop".
    failures: int = 3
    window_seconds: int = 60
    open_seconds: int = 60


class GuardConfig(BaseModel):
    """SRCH-33: what WERA's Redis remembers in front of a paid or rate-limited provider."""

    # A query's answer, shared by every search that asks it. Shorter than SRCH-10's six hours
    # because this one is keyed on the query alone, not the run: three hours means the same
    # question asked twice in an afternoon is free, and anything posted since is found by evening.
    cache_minutes: int = 180
    # 18 Nov: per provider, where postings move slowly enough to keep an answer longer — a job API's
    # answer for a day, Serper's for six hours. Bigger shared buckets make every later search,
    # and later every person in the same industry, cheaper. Unlisted: `cache_minutes`.
    cache_minutes_by: dict[str, int] = {}
    # How long a caller that is fetching an answer holds it for the others asking the same thing.
    # Longer than one provider call with its retries, so the waiters rarely give up and pay too.
    lock_seconds: int = 15
    breaker: BreakerConfig = BreakerConfig()
    # Units a day per provider (Serper: queries answered), every run and person counted. A search
    # stops asking at `stop_at` of it, leaving the rest for the scheduled runs. Unlisted: no limit.
    daily: dict[str, int] = {}
    # 8 Dec (M31): a plan's month per provider, spread evenly: `daily` becomes month ÷ 30 for every
    # provider listed here and not in `daily` itself (`_daily_from_monthly`).
    monthly: dict[str, int] = {}
    stop_at: float = 0.8
    # 31 Nov: the part of a provider's searches' share kept back for scheduled runs. An interactive search
    # stops at (1 - this) of `stop_at`, so a scheduled run always finds its share still there.
    scheduled_reserve: float = 0.2

    @model_validator(mode="after")
    def _daily_from_monthly(self) -> "GuardConfig":
        for provider, month in self.monthly.items():
            self.daily.setdefault(provider, max(month // 30, 1))
        return self


class FeedConfig(BaseModel):
    """SRCH-31/32: one job API. `terms_reviewed_on` is the gate, as it is for a board in sites.yaml:
    `null` means WERA never calls it, whatever else is set."""

    enabled: bool = True
    terms_reviewed_on: date | None = None
    # Searches one search may send to it, one per title (and city). There is no cap on what it may
    # queue (20 Nov): every API's leads join one pool ranked by CV similarity, read best first.
    max_searches: int = 3
    # A feed with no search (Arbeitnow, 22 Nov): the pages of its latest jobs read, and how many of
    # the jobs that match the plan become leads. Unused by the APIs that search.
    max_pages: int = 10
    max_leads: int = 40


class VendorSwitch(BaseModel):
    """8 Dec (M33): one ATS vendor's switch (`ats_feeds.vendor_allowed`): a vendor WERA reads is read
    unless `enabled` is false, and a board of a switched-off vendor is never fetched, watched or adopted."""

    enabled: bool = True


class CrawlerHost(BaseModel):
    """M32: one host's pace — requests a second, and how many may go at once after a quiet spell."""

    rps: float = 1.0
    burst: int = 2


class CrawlerRefresh(BaseModel):
    """M32: how often a board is read again, between these, by how often it has changed."""

    min_hours: float = 2
    max_hours: float = 48


class CrawlerEmbed(BaseModel):
    """M32: the embedding pass over new postings, which runs beside the fetching and never ahead of it."""

    enabled: bool = True
    batch: int = 64  # postings embedded at once
    pause_seconds: float = 1.0  # between batches, so the CPU goes to the fetch threads too
    idle_seconds: float = 60.0  # how long the pass sleeps when nothing is waiting


class CrawlerConfig(BaseModel):
    """M32 (8 Dec): the shared postings crawler (`wera crawler`). Shadow only until M34 reads the corpus.

    `hosts` keys are an API host (`boards-api.greenhouse.io`) or a tenant pattern (`*.recruitee.com`);
    an unlisted host gets `default_rps`/`default_burst`. `vendor_caps` bounds a vendor across all of
    its hosts, for the vendors whose boards are each employer's own subdomain on one infrastructure.
    """

    enabled: bool = False
    # Boards fetched at once, each on its own thread. The rate limiter, not this, sets the pace per host.
    concurrency: int = 8
    hosts: dict[str, CrawlerHost] = {}
    default_rps: float = 1.0
    default_burst: int = 2
    vendor_caps: dict[str, float] = {}
    # 21 Dec: the per-host turns in Redis, shared by every crawler process, only when this says several
    # run. One process keeps them in its own buckets: a turn in Redis was a script and three or four
    # commands for every request, most of the Upstash free tier's 500k a month (184k on 20 Dec alone).
    shared_limits: bool = False
    refresh: CrawlerRefresh = CrawlerRefresh()
    # How long a claimed board is held for its worker; past it another worker may take it again.
    lease_seconds: int = 600
    # How long a request waits for its host's turn before the board is left for the next cycle.
    max_wait_seconds: float = 30.0
    # Transport errors and 429/5xx answers retried per request, with jittered backoff.
    retries: int = 2
    # How long an idle worker waits when no board is due.
    idle_seconds: float = 15.0
    embed: CrawlerEmbed = CrawlerEmbed()
    # Closed postings are deleted this long after they close: the corpus is re-crawlable, not a record.
    retain_closed_days: int = 30
    # The User-Agent, with a way to reach whoever runs it — what a board's operator looks for in a log.
    contact: str = "WERA/0.1 (+https://github.com/NKda1/Wera)"


class HarvestFeed(BaseModel):
    """9 Dec (M35): one job API's daily bulk harvest into the corpus. The feed's own `enabled` and
    `terms_reviewed_on` (`feeds:`) gate it as they gate a search; this can only turn it off."""

    enabled: bool = True
    # Pages one harvest reads at most: Himalayas' browse (20 a page), each of Reed's roles (100 a page),
    # USAJobs' day (500 a page). Arbeitnow reads `feeds.arbeitnow.max_pages`, the pages its searches read.
    max_pages: int = 10
    # Reed: the most-wanted roles asked across the accounts that look in the UK, and the details calls
    # (one a posting, for its whole text) spent on postings the corpus doesn't hold yet.
    max_queries: int = 10
    max_details: int = 200
    # USAJobs: postings from the last this-many days (`DatePosted`); a day's overlap writes nothing.
    days: int = 2


class HarvestPrewarm(BaseModel):
    """9 Dec (M35): the nightly pre-warm — the most-asked (title × place) questions across every account's
    profile asked once each, so the day's searches find them in the shared 24-hour answers."""

    enabled: bool = True  # within `harvest.enabled`
    hour: int = 4  # UTC, after the harvest: the meters' day has started, so the answers last through it
    minute: int = 30
    max_per_provider: int = 50  # asks per job API a night, most-wanted first
    min_accounts: int = 1  # an ask fewer accounts make than this is left to the searches themselves
    # An answer already shared with less than this left is asked again, so it lasts the day.
    refresh_hours: float = 12.0


class HarvestConfig(BaseModel):
    """9 Dec (M35): the job APIs harvested in bulk into the corpus once a day (`wera harvest`), and the
    nightly pre-warm (`wera prewarm`). Off unless `enabled`; Adzuna, Careerjet and Jooble are never
    harvested (pay-per-click, or the person's IP), only pre-warmed."""

    enabled: bool = False
    hour: int = 3  # UTC
    minute: int = 30
    feeds: dict[str, HarvestFeed] = {}
    # An API host's pace, over `crawler.hosts` (Himalayas allows 60 a minute).
    hosts: dict[str, CrawlerHost] = {}
    # A feed posting this old (by its posted date), or past its closing date, is closed: SRCH-24's window.
    max_age_days: int = 21
    prewarm: HarvestPrewarm = HarvestPrewarm()


class DiscoverySaved(BaseModel):
    """9 Dec (M36): the nightly adoption — the boards every account's open jobs and the corpus's open
    feed postings name in their apply links, each confirmed by one fetch (`board_discovery.adopt_nightly`)."""

    enabled: bool = False  # the scheduled job; `wera discover saved` runs it whatever this says
    max_fetches: int = 200  # confirming fetches a pass; the rest wait for the next night


class DiscoveryRetag(BaseModel):
    """9 Dec (M36): each board's role families and countries read from its own open postings."""

    enabled: bool = False  # the scheduled job; `wera companies retag` runs it whatever this says


class DiscoveryGaps(BaseModel):
    """9 Dec (M36): Serper `site:` searches aimed where demand outruns the corpus (`board_discovery.gaps`)."""

    enabled: bool = False  # the scheduled job; `wera discover gaps` runs it whatever this says
    # The share of the Serper day (`guard.daily.serper`) one pass may send, and never the lookups' reserve.
    serper_share: float = 0.1
    # A (role family × country) is a gap while its open postings are fewer than this per account wanting it.
    postings_per_account: int = 50
    sites_per_query: int = 4  # `site:` operators OR'd into one query, well inside Google's 32 words
    pages: int = 3  # result pages a query rotates through, one a day, so a daily re-ask finds new boards
    max_fetches: int = 100  # confirming fetches a pass


class DiscoveryCommonCrawl(BaseModel):
    """9 Dec (M36): `wera discover commoncrawl`, manual only. The index is a free public service run on
    donated capacity, so it is asked one request at a time, slowly, and backed off on a 503."""

    max_confirm: int = 200  # boards confirmed by a fetch a run (`--limit` overrides)
    max_pages: int = 5  # CDX pages read per URL pattern a run
    delay_seconds: float = 2.0  # between requests to index.commoncrawl.org
    retries: int = 4  # on a 503 or 429 (its "slow down"), each after a doubling wait from `retry_seconds`
    retry_seconds: float = 10.0
    timeout_seconds: float = 60.0  # a CDX page can take a while to come back


class DiscoveryConfig(BaseModel):
    """9 Dec (M36): discovery at scale — the corpus filled from every link, gap and index WERA can read."""

    # A board a pass fetched that didn't answer, or answered with no jobs, is recorded (not in service)
    # and not fetched again by these passes for this many days, so a bounded pass keeps finding new ones.
    retry_days: int = 14
    saved: DiscoverySaved = DiscoverySaved()
    retag: DiscoveryRetag = DiscoveryRetag()
    gaps: DiscoveryGaps = DiscoveryGaps()
    commoncrawl: DiscoveryCommonCrawl = DiscoveryCommonCrawl()


class MatcherConfig(BaseModel):
    """9 Dec (M34): the watchlist as "match the corpus" (`wera_agent.match`).

    `mode` is the platform's switch, and an account's own (`wera match mode`) overrides it, so one
    account can go first: `legacy` fetches each watched board per account, as before; `shadow` does
    that and also runs the matcher, logging what it would have found and storing nothing from it;
    `corpus` reads the account's matches from the shared postings instead of fetching any board.
    """

    mode: Literal["legacy", "shadow", "corpus"] = "legacy"
    # Which postings an account is matched against: the crawler's employer boards ("ats"). A job API's
    # harvest ("feed", M35) stays out of the watchlist until corpus-first search reads it.
    source_kinds: list[str] = ["ats"]
    # `wera worker`: accounts matched at once, each on its own thread.
    workers: int = 4
    # An account is matched again this long after its last pass, or sooner when the corpus has new
    # postings past its watermark and `new_postings_minutes` have gone by since that pass.
    every_hours: float = 3.0
    new_postings_minutes: int = 30
    # How long a claimed account is held for its worker; past it another worker may take it again.
    lease_seconds: int = 900
    # A failed pass is tried again after this, doubled per failure in a row, up to `every_hours`.
    retry_minutes: int = 5
    # How long an idle worker waits when no account is due.
    idle_seconds: float = 30.0
    # Postings changed in the last this-many seconds are left for the next pass: a crawler's write that
    # commits late, or a clock a little behind, would otherwise slip in behind the watermark unread.
    lag_seconds: int = 120
    # Postings read per query while percolating.
    chunk: int = 5000
    # Taken off `prefilter.TITLE_MEANING_MIN` when comparing by a stored title vector (the normalised
    # title, in float16) rather than the filter's own (the title as written): a candidate is only a
    # candidate, and the filter decides.
    cosine_margin: float = 0.05
    # The most jobs a pass between the morning ones scores (the day's allowance still bounds it); 0
    # leaves them waiting for the morning's pass or "Find more".
    refresh_scores: int = 8


class SearchConfig(BaseModel):
    """13 Dec (M35): corpus-first search (`match.corpus_first`).

    With `corpus_first` (or an account's own `corpusFirst`, `wera match corpus-first`), a search asks
    the shared postings corpus before anything else: the account's matches there, open, first seen in
    the last `corpus_days`, not already saved, at most `corpus_max` of them, are judged and scored as
    a tier of their own. The job APIs, Serper and Firecrawl are asked only when that leaves the search
    short of `surface.min`.
    """

    corpus_first: bool = False
    # The corpus's postings a search reads: employers' boards ("ats") and the job APIs' harvest ("feed").
    corpus_source_kinds: list[str] = ["ats", "feed"]
    # Postings first seen longer ago than this are left out: the search's widest window (SRCH-24).
    corpus_days: int = 21
    # The most corpus candidates one search saves and judges, best CV match first.
    corpus_max: int = 60


class RateLimitConfig(BaseModel):
    """15 Dec (M42): the agent's own per-account request limit (`wera_agent.ratelimit`), behind the web
    app's. Generous: it is defence in depth, and fails open without Redis."""

    enabled: bool = True
    per_minute: int = 300


PLAN_NAMES = ("beta", "standard", "pro")


class PlanConfig(BaseModel):
    """15 Dec (M47): what one plan allows one account (`plans:` in config/wera.yaml, `services/plans.py`).
    Every limit is required, so a plan can't quietly fall back to a value nobody chose."""

    model_config = {"extra": "forbid"}

    # Jobs scored in any 24 hours (`Store.score_allowance`); self-hosted, `max_scored_per_day`.
    scores_per_day: int = Field(ge=0)
    # Model spend over any seven days (`gateway.weekly_limit`); an admin's per-account budget wins.
    weekly_budget_usd: float = Field(ge=0, le=1000)
    # Board searches started in any 24 hours, scheduled and manual alike (429 PLAN_LIMIT past it).
    searches_per_day: int = Field(ge=0)
    # Serper queries in a calendar month (UTC), per account; past it a search skips Serper, not the free sources.
    serper_per_month: int = Field(ge=0)
    # Firecrawl credits over any seven days; self-hosted, `max_credits_per_week`.
    firecrawl_per_week: int = Field(ge=0)


def _default_plans() -> dict[str, PlanConfig]:
    """Today's values (15 Dec), for a config without `plans:`."""
    beta = PlanConfig(
        scores_per_day=100, weekly_budget_usd=1.5, searches_per_day=6, serper_per_month=1500, firecrawl_per_week=600
    )
    return {"beta": beta}


class SchedulerConfig(BaseModel):
    """15 Dec (M44): the schedule's own settings. Platform jobs (backup, rollup, harvest, discovery) run in
    UTC, the meters' days; the daily intake and each scheduled search in `timezone`, because "06:30" means
    the person's morning."""

    timezone: str = "Europe/London"


class KillConfig(BaseModel):
    """15 Dec (M45): the kill switches. Each one, when true, stops one kind of work at once: the crawler's
    workers (`crawler`), every fit score (`scoring`), the job APIs' daily harvest (`harvest`), and every new
    search or intake run (`search`). An admin's override from /admin (a `kv` row) wins over these, so a
    switch can be thrown without editing this file on the host (`services.kill`)."""

    crawler: bool = False
    scoring: bool = False
    harvest: bool = False
    search: bool = False


class BalancesConfig(BaseModel):
    """15 Dec (M45): the six-hourly balance check (`services.balances`). The admins are emailed when a
    balance is below `warn_below` of its plan, or the forecast runs out in fewer than `forecast_days`."""

    warn_below: float = 0.2
    forecast_days: float = 7
    # The database's plan, for the size check: Supabase Pro includes 8 GB.
    db_size_limit_mb: int = 8192


class WeraConfig(BaseModel):
    models: Models
    fallbacks: dict[str, list[str]] = {}
    prices: dict[str, Price]
    providers: dict[str, ProviderRouting] = {}
    tasks: dict[str, Task]
    weights: Weights
    crawl_cache: CrawlCacheConfig = CrawlCacheConfig()
    guard: GuardConfig = GuardConfig()
    feeds: dict[str, FeedConfig] = {}
    # 8 Dec (M33): ATS vendor → its switch. A vendor missing here is on.
    ats_vendors: dict[str, VendorSwitch] = {}
    lifecycle: LifecycleConfig = LifecycleConfig()
    crawler: CrawlerConfig = CrawlerConfig()
    # 9 Dec (M34): the watchlist matched against the corpus, behind `matcher.mode` (legacy by default).
    matcher: MatcherConfig = MatcherConfig()
    # 9 Dec (M35): the job APIs harvested into the corpus, and the nightly pre-warm.
    harvest: HarvestConfig = HarvestConfig()
    # 13 Dec (M35): corpus-first search, off by default.
    search: SearchConfig = SearchConfig()
    # 15 Dec (M42): the agent's per-account request limit.
    ratelimit: RateLimitConfig = RateLimitConfig()
    # 15 Dec (M44): the intake jobs' time zone.
    scheduler: SchedulerConfig = SchedulerConfig()
    # 15 Dec (M45): the kill switches, the providers switched off, and the balance check.
    kill: KillConfig = KillConfig()
    providers_off: list[str] = []
    balances: BalancesConfig = BalancesConfig()
    # 15 Dec (M47): the plans, and the one every account starts on.
    plans: dict[str, PlanConfig] = Field(default_factory=_default_plans)
    default_plan: str = "beta"
    max_queries: int = 20
    max_pages: int = 30
    max_credits_per_run: int = 100
    # Firecrawl credits over any seven days, every run counted. A run that would cross it stops
    # paying (`SearchCaps.max_credits`) and ends `partial`; the free paths — the Harvester, the
    # watchlist, the local scrape rungs — carry on regardless.
    max_credits_per_week: int = 600
    discovery_max_queries: int = 8
    # 9 Dec (M36): discovery at scale (nightly adoption, retagging, gap searches, Common Crawl).
    discovery: DiscoveryConfig = DiscoveryConfig()
    # SRCH-20: the most Serper queries one search may send, across every tier the 8–12 rule asks for.
    max_serper_queries: int = 30
    # SRCH-32 (21 Nov): one search's lookups — a Serper search each for the employer's own posting
    # behind a job API's snippet lead, an aggregator's copy, or a preview a short search reads.
    # One allowance, shared by all three, on top of `max_serper_queries` and inside the day's.
    lookups_per_search: int = 15
    max_scored_per_day: int = 100
    # Jobs scored at once (`intake.judge`); 1 on SQLite whatever this says.
    scoring_workers: int = 6
    # SRCH-26: 8–12 jobs a search. Replaces MATCH-05's two batches of eight, which scored sixteen
    # whether anyone wanted them or not; `max_scored_per_day` is still the day's ceiling.
    surface: SurfaceConfig = SurfaceConfig()
    search_progress: SearchProgress = SearchProgress()
    markets: MarketsConfig = MarketsConfig()
    source_share: SourceShareConfig = SourceShareConfig()
    rotation: RotationConfig = RotationConfig()
    hunt: HuntConfig = HuntConfig()
    upskills: UpskillsConfig = UpskillsConfig()
    company_brief: CompanyBriefConfig = CompanyBriefConfig()
    letters: LettersConfig = LettersConfig()
    optimise: OptimiseConfig = OptimiseConfig()
    # SRCH-30: hosts an open search often returns, each with a posting path there, whose robots.txt
    # is asked before a search alongside the boards'. Those that refuse it are left out.
    unreadable_hint: dict[str, str] = {}

    @property
    def scored_per_run(self) -> int:
        """How many jobs one run scores — the surface's ceiling, never more than the day allows."""
        return min(self.surface.max, self.max_scored_per_day)

    # LTR-04. Empty disables the check, which is why it's a config list rather than a constant:
    # the phrases that read as filler are a matter of taste and of language.
    letter_banned_phrases: list[str] = []
    # ATSC-03's target. Read by `nodes.ats.reconcile_skills`, which stops adding skills once
    # coverage clears it. It was dead config until then: the retry rule that was meant to use it
    # hardcoded 0.75 and was never passed this value.
    ats_threshold: float = 0.75
    weekly_budget_usd: float = 5
    cv_pages: int = 1
    # SRCH-27: whether Settings offers "Clear jobs", which deletes every job, application and pack
    # on demand (`Store.clear_jobs`), and whether a person may start fresh on a new CV upload.
    # Off unless the config turns it on. **A testing control, and it must be off before accounts
    # exist** (see Phase 3 M1: admin-only once accounts do).
    allow_clear_jobs: bool = False
    # How much of a job posting the prompts that *write* may see. The ad's first part is the job;
    # the rest is benefits, boilerplate and legal. `prefilter.job_text` has always capped at
    # 2,000 characters, while `cv.tailor`, `letter.write` and `answers.draft` sent the whole
    # thing — so the uncapped prompts were the expensive ones. Generous enough to keep the
    # company facts a letter has to quote (LTR-02/06), which sit in the body, not the tail.
    job_description_limit: int = 6000
    llm_timeout_seconds: int = 180
    llm_max_retries: int = 1

    @model_validator(mode="after")
    def _plans_named(self) -> "WeraConfig":
        """15 Dec (M47): only the plans `users.plan` can hold, and a default that is one of them."""
        unknown = sorted(set(self.plans) - set(PLAN_NAMES))
        if unknown:
            raise ValueError(f"plans: {', '.join(unknown)} isn't a plan (the plans are {', '.join(PLAN_NAMES)})")
        if self.default_plan not in self.plans:
            raise ValueError(f"default_plan {self.default_plan!r} isn't in plans ({', '.join(self.plans) or 'none'})")
        return self

    def plan(self, name: str | None) -> PlanConfig:
        """A plan's limits; a name the config doesn't list is the default plan's (a plan taken out of the file)."""
        return self.plans.get(name or "") or self.plans[self.default_plan]

    def task(self, name: str) -> Task:
        try:
            return self.tasks[name]
        except KeyError:
            raise KeyError(f"{name} isn't in config/wera.yaml tasks (SPEC §9.3)") from None

    def price(self, model: str) -> Price:
        """An unlisted model is charged at `default`, never at zero."""
        return self.prices.get(model) or self.prices["default"]


def _load(name: str) -> dict:
    with open(CONFIG_DIR / name, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _following(filename: str):  # noqa: ANN202 — a decorator
    """`lru_cache`, emptied whenever `config/<filename>` changes on disk (4 Dec, M5).

    With several API workers, `write_sites` in one worker cleared only that worker's cache, and
    the others served the old site list until a restart. A `stat` per read is cheap next to that.
    `cache_clear` still works, for the writer and the tests."""

    def wrap(fn):  # noqa: ANN001, ANN202
        cached = lru_cache(fn)
        seen: dict[str, int | None] = {"mtime": None}

        @wraps(fn)
        def read():  # noqa: ANN202
            try:
                mtime: int | None = (CONFIG_DIR / filename).stat().st_mtime_ns
            except OSError:
                mtime = None
            if mtime != seen["mtime"]:
                cached.cache_clear()
                seen["mtime"] = mtime
            return cached()

        read.cache_clear = cached.cache_clear  # type: ignore[attr-defined]
        return read

    return wrap


@_following("sites.yaml")
def sites() -> list[Site]:
    out = sites_file().sites
    # SRCH-03: linkedin.com can never be a search site, whatever the file says. Enforced at the
    # load boundary, which is why nothing downstream has to remember it.
    return [s for s in out if not (s.domain == "linkedin.com" or s.domain.endswith(".linkedin.com"))]


@_following("sites.yaml")
def sites_file() -> SitesFile:
    """config/sites.yaml, including the file-level settings discovery needs.

    Backward compatible with the bare `{sites: [...]}` the file was: both new keys default.
    """
    return SitesFile.model_validate(_load("sites.yaml"))


@lru_cache
def senders() -> list[Sender]:
    return [Sender.model_validate(s) for s in _load("senders.yaml").get("senders", []) if s.get("enabled", True)]


@lru_cache
def companies_file() -> CompaniesFile:
    return CompaniesFile.model_validate(_load("companies.yaml"))


@lru_cache
def industries_file() -> IndustriesFile:
    return IndustriesFile.model_validate(_load("industries.yaml"))


def industries() -> dict[str, str]:
    """4 Dec (M15): industry id → label, the industries the Job Type QA offers, in the file's order.
    Until 4 Dec this was the NACE letters, which are now `nace_sections()`."""
    return {i.id: i.label for i in industries_file().industries}


def industry_words() -> dict[str, list[str]]:
    """Industry id → the words a job's text is matched on (`services.persona.industry_rank`)."""
    return {i.id: list(i.words) for i in industries_file().industries}


def nace_sections() -> dict[str, str]:
    """NACE Rev. 2 section letter → label: the tags companies carry (ATS-05)."""
    return {s.code: s.label for s in industries_file().sections}


def nace_industries() -> dict[str, list[str]]:
    """NACE section letter → the industry ids it maps to: the one legacy mapping table (4 Dec, M15)."""
    known = industries()
    return {s.code: [i for i in s.industries if i in known] for s in industries_file().sections}


@lru_cache
def organisations_file() -> OrganisationsFile:
    path = CONFIG_DIR / "organisations.yaml"
    return OrganisationsFile.model_validate(_load("organisations.yaml")) if path.exists() else OrganisationsFile()


def organisations() -> list[Organisation]:
    """The organisations a run may read: enabled, and with their terms reviewed."""
    return [o for o in organisations_file().organisations if o.enabled and o.reviewed]


_SITES_HEADER = """\
# Boards searched by Firecrawl (SPEC §9.2, SRCH-04). linkedin.com is always excluded and can't
# be listed here.
#
# `terms_reviewed_on` IS THE GATE. A site with `null` there is loaded, shown in the UI and never
# searched. Setting a date is a record that a person read that site's terms of service and its
# robots.txt and decided WERA may search it (SPEC §11.3) — it is not a convenience flag, and
# nothing in the code will set it for you.
#
# `countries` (ISO 3166-1 alpha-2) is what the search profile selects on (SRCH-11). Most boards
# are national, so a search for work in Berlin should never spend credits asking a UK graduate
# board. A site with no `countries` is treated as serving everywhere, because an untagged board
# quietly vanishing from every search looks identical to a board that broke.
#
# WERA PROPOSES ENTRIES HERE (SRCH-12). Every `discover_every_days`, a board search also looks
# for boards carrying your target titles and appends what it finds with `terms_reviewed_on: null`
# and a `discovered_on` date, plus `examples` — the postings it matched on, so you have something
# real to look at. Discovery is append-only: it never removes or reorders an entry.
#
# `declined_on` means you said no. That entry is never proposed again and never searched.
#
# To add a board by hand, append an entry with no `discovered_on` and fill in the review date
# yourself once you have actually read the terms:
#
#   - domain: example-jobs.com
#     name: Example Jobs
#     terms_reviewed_on: 2026-01-31
#     countries: [GB]
#     region: europe
"""


def write_sites(data: SitesFile) -> Path:
    """Rewrites config/sites.yaml and forgets the cached copies (SRCH-12).

    Entries are built field by field rather than through `model_dump(exclude_none=True)`. That
    difference is deliberate and load-bearing: dropping a
    `None` here would drop `terms_reviewed_on: null`, and that explicit null is the line that
    makes a discovered site unsearchable. Omitting it would read as "no opinion" to a human and
    would be the one field this file exists to be unambiguous about.

    SRCH-03 is re-applied on the way out, so a denied host cannot be written even by a caller
    that built the list carelessly.
    """
    kept = [s for s in data.sites if not (s.domain == "linkedin.com" or s.domain.endswith(".linkedin.com"))]
    entries = []
    for s in kept:
        entry: dict[str, Any] = {
            "domain": s.domain,
            "name": s.name,
            # Always written, never omitted. See the docstring.
            "terms_reviewed_on": s.terms_reviewed_on.isoformat() if s.terms_reviewed_on else None,
        }
        if s.countries:
            entry["countries"] = [c.strip().upper() for c in s.countries]
        if s.region != "global":
            entry["region"] = s.region
        for key, value in (("discovered_on", s.discovered_on), ("declined_on", s.declined_on)):
            if value is not None:
                entry[key] = value.isoformat()
        if s.matched:
            entry["matched"] = s.matched
        if s.robots_ok is not None:
            entry["robots_ok"] = s.robots_ok
        if s.examples:
            entry["examples"] = s.examples
        if s.languages:
            entry["languages"] = [lang.strip().lower() for lang in s.languages]
        if s.sectors:
            entry["sectors"] = s.sectors
        if s.posting_pattern:
            entry["posting_pattern"] = s.posting_pattern
        entries.append(entry)

    body = {"max_sites": data.max_sites, "discover_every_days": data.discover_every_days, "sites": entries}
    path = CONFIG_DIR / "sites.yaml"
    path.write_text(_SITES_HEADER + "\n" + yaml.safe_dump(body, sort_keys=False, allow_unicode=True, width=100), encoding="utf-8")
    # Both, or the write is invisible for the life of the process — `sites()` reads through
    # `sites_file()` and each is cached separately.
    sites_file.cache_clear()
    sites.cache_clear()
    return path


class DegreeField(BaseModel):
    """One field's starter programmes (UPSK-05): `match` words find it in the search plan's field."""

    match: list[str] = []
    programmes: list[str] = []


class DegreesFile(BaseModel):
    """config/degrees.yaml: the programmes each field's employers most often name, shown on
    Upskills until the postings read name `starter_until` of their own."""

    starter_until: int = 5
    fields: dict[str, DegreeField] = {}

    def for_field(self, field: str | None) -> list[str]:
        """The starter programmes for a plan's field, by the first field whose words it contains."""
        text = (field or "").lower()
        for entry in self.fields.values():
            if any(word.lower() in text for word in entry.match):
                return list(entry.programmes)
        return []


@lru_cache
def degrees() -> DegreesFile:
    try:
        return DegreesFile.model_validate(_load("degrees.yaml"))
    except FileNotFoundError:
        return DegreesFile()


@lru_cache
def wera() -> WeraConfig:
    return WeraConfig.model_validate(_load("wera.yaml"))

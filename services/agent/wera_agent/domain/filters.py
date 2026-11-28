"""Hard filters, applied before any model call (MATCH-01).

These are rules, not judgement: an excluded word in the title, a city the person doesn't want,
a seniority above what they are looking for. Running them first is what keeps the model bill
down — a job rejected here costs nothing.

A filtered job is **hidden, not deleted**, and it carries the reason. That matters: a filter is
a guess about what someone wants, and they can look at what it hid and disagree.
"""

import re

from ..clock import iso, now_ms, parse_ms
from ..schemas.jobs import Job
from ..schemas.profile import SearchProfile
from . import grades, places
from .dedupe import normalise_title
from .places import COUNTRIES

# Seniority words that put a job above an early-career search, in the order they are reported.
ABOVE = ("principal", "staff", "head of", "director", "vp ", "lead ", "senior", "sr.", "sr ")

# Levels a person can be looking for. Anything in ABOVE is above all of them.
EARLY = ("intern", "graduate", "junior", "entry", "mid")

# MATCH-01, title relevance. Words that say what *level* a role is, not what the job is. They
# are dropped from both sides before comparing, which is what lets a target of "Graduate
# Software Engineer" match a posting called "Software Engineer II" — and leaves the seniority
# judgement to `too_senior`, which has a better message for it.
LEVEL_WORDS = frozenset(
    {
        *EARLY,
        "senior",
        "principal",
        "staff",
        "lead",
        "head",
        "director",
        "vp",
        "associate",
        "assistant",
        "trainee",
        "apprentice",
        "placement",
        "i",
        "ii",
        "iii",
        "iv",
        "1",
        "2",
        "3",
        "4",
        "l1",
        "l2",
        "l3",
        "l4",
        "e3",
        "e4",
        "e5",
        "of",
        "the",
        "and",
    }
)

# Job titles that mean the same work. `dedupe.ABBREVIATIONS` deliberately doesn't carry these:
# for de-duplication, "Software Developer" and "Software Engineer" at one company are two
# postings and must not be merged. For *relevance* they are the same job, and someone whose
# target is "Software Engineer" would be annoyed to find the Developer posting hidden.
SAME_WORK = {"developer": "engineer", "programmer": "engineer", "dev": "engineer"}

# Qualifiers a title carries in brackets — "(Python)", "(12-month FTE)". Dropped from both
# sides: requiring a target's bracketed note to appear in the posting hides good matches.
_BRACKETS = re.compile(r"[(\[{][^)\]}]*[)\]}]")


def _words(text: str) -> str:
    return f" {re.sub(r'[^a-z0-9+#./ ]+', ' ', text.lower())} "


def _singular(word: str) -> str:
    """ "Engineers" and "Engineer" are the same job. Both sides get this, so it stays even."""
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def title_tokens(title: str) -> set[str]:
    """What a title is *about*, with level, brackets, plurals and filler removed."""
    words = normalise_title(_BRACKETS.sub(" ", title)).split()
    return {_singular(SAME_WORK.get(w, w)) for w in words} - LEVEL_WORDS


def matches_a_target(title: str, targets: list[str]) -> bool:
    """Whether a posting is one of the kinds of job this person is looking for (MATCH-01).

    A target matches when every word it is *about* appears in the posting's title: "Software
    Engineer" matches "Senior Software Engineer, Payments" but not "Sales Engineer".

    Subset in that direction, and only that direction, is the whole point — a posting may be
    more specific than the target, never less. `dedupe.title_similarity` is deliberately *not*
    used as a fallback here even though it is the house measure for titles elsewhere: it is
    built on `token_set_ratio`, which scores 100 when either side's words contain the other's.
    That is right for de-duplication, where the question is symmetric, and wrong here, where it
    quietly let a bare "Engineer" satisfy a target of "AI Engineer" — which is every vacancy at
    a watched company, the exact problem this filter exists to solve.

    With no targets this is False, because nothing can match an empty list. The decision to
    hide nothing in that case belongs to `title_mismatch`, which is where the policy lives.
    """
    posting = title_tokens(title)
    if not posting:
        return True  # nothing to judge; let the scorer decide
    return any(wanted and wanted <= posting for wanted in (title_tokens(t) for t in targets))


# The reasons a job is hidden for where it is. `store.refilter_where` reads them back.
ELSEWHERE = "Location isn't in your search"
UNPLACED = "Couldn't tell where this is"

# The reason a job scored under the fit bar is hidden with (19 Nov); `FIT_BELOW` starts it.
FIT_BELOW = "Fit "


def fit_below(total: float, bar: float) -> str:
    return f"{FIT_BELOW}{total:.1f}, below your bar of {bar:g}"


# The reason a near miss is hidden with, and what the hidden list sorts on.
NEAR_MISS = "Close to your titles, but not one of them"
_EARLY_IN_TITLE = re.compile(
    r"(^|\W)(intern|internship|graduate|grad|junior|entry|early careers?|apprentice|trainee)(\W|$)", re.I
)


def near_miss(title: str, profile: SearchProfile) -> bool:
    """A title that isn't a target but is plausibly the same kind of job (14 Nov).

    "Graduate Data Engineer" against "Software Engineer": it shares a word the targets are about
    and says it is early-career, which an account executive's or a staff engineer's title doesn't.
    Two shared words do without the level word. Never a reason to *show* a job — only to list it
    first among the hidden, where the person can bring it back.
    """
    posting = title_tokens(title)
    wanted = set().union(*(title_tokens(t) for t in profile.titles if t.strip())) if profile.titles else set()
    shared = posting & wanted
    return len(shared) >= 2 or (len(shared) == 1 and bool(_EARLY_IN_TITLE.search(title)))


def title_mismatch(title: str, profile: SearchProfile) -> str | None:
    """MATCH-01: a job that isn't the kind of work this person asked for.

    This is what makes the ATS watchlist usable. A watched company's board carries every
    vacancy it has — account executives, recruiters, warehouse staff — and without this the
    only things standing between those and the scoring tier are an embedding and a paid model
    call. The filters are free; that is the whole reason they run first.

    It fails open on an empty target list, because "no titles yet" is a profile that hasn't
    been set up, not a request to hide everything.
    """
    if not [t for t in profile.titles if t.strip()]:
        return None
    if matches_a_target(title, profile.titles) or close_in_meaning(title, profile.titles):
        return None
    return "Not one of your target titles"


def close_in_meaning(title: str, targets: list[str]) -> bool:
    """A title that means one of the targets without carrying all of its words (20 Nov):
    "Equity Analyst" for "Equity Research Analyst", "Commercial Finance Analyst" for "Financial
    Analyst". The word rule dropped 274 of the 606 leads a finance search found that day, these
    among them. Judged by the local embedding against `prefilter.TITLE_MEANING_MIN`; the excluded
    words and the seniority rule run before this and are unchanged by it. Only the real embedder
    says anything here (`prefilter.title_closeness`), so the demo and the tests keep the word rule.
    """
    from ..nodes import prefilter  # the embedding lives with the pre-filter, which loads it once

    closeness = prefilter.title_closeness(title, targets)
    return closeness is not None and closeness >= prefilter.TITLE_MEANING_MIN


def excluded_term(title: str, profile: SearchProfile) -> str | None:
    """The person's own exclusion list, matched whole-word so "Lead" doesn't hit "Leadership"."""
    haystack = _words(title)
    for term in profile.exclude:
        if not term.strip():
            continue
        if re.search(rf"(^|\W){re.escape(term.lower().strip())}(\W|$)", haystack):
            return term
    return None


def too_senior(title: str, profile: SearchProfile) -> str | None:
    """A title above every level the profile asks for.

    The profile's own levels are what decide this, which took a fix to become true. The old
    version compared each word in `ABOVE` against `profile.seniority` and skipped any that
    matched — but `ABOVE` holds "senior", "staff", "lead"… and `Seniority` only allows
    "intern"/"graduate"/"junior"/"entry"/"mid", so the two sets could never intersect and the
    skip was unreachable. `profile.seniority` therefore had **no effect on filtering at all**;
    it only ever reached the model's prompt. Someone who added "mid" to widen their search got
    exactly the same hidden list as before, which is the sort of setting that teaches people the
    product doesn't listen.

    Now the levels the profile asks for are mapped to the title words that mean them, and a
    level the person wants is never a reason to hide a job. An empty list means "no level stated",
    which keeps the early-career default rather than hiding nothing — a profile with no levels is
    one that hasn't been set up, not a request to see Director roles.
    """
    haystack = _words(title)
    for word in ABOVE:
        if word.strip() in accepted_level_words(profile):
            continue
        if re.search(rf"(^|\W){re.escape(word.strip())}(\W|$)", haystack):
            return word.strip()
    return None


# Which title words a given level in the profile makes acceptable. Only the levels that overlap
# `ABOVE` need an entry — the early ones are never a reason to hide anything.
LEVEL_ACCEPTS: dict[str, tuple[str, ...]] = {
    "mid": (),  # mid-level is still below "Senior"; it widens the *scoring*, not this filter
    "senior": ("senior", "sr.", "sr"),
    "lead": ("lead", "staff"),
    "principal": ("principal", "staff"),
}


# SRCH-34: which grade levels a profile's levels take. An entry-level grade is below everything
# and never hidden; an internship is for a profile looking for one, or a graduate's (the UN's are
# open to recent graduates), or one that names no level, which reads as early-career.
GRADE_TAKEN_BY: dict[str, set[str]] = {
    "intern": {"intern", "graduate"},
    "mid": {"mid", "senior", "lead", "principal"},
    "senior": {"senior", "lead", "principal"},
    "director": {"principal"},
}


def grade_level(job: Job) -> str | None:
    """The level an international organisation's grade puts a post at, or None."""
    post = job.international
    if post is None or not post.grade:
        return None
    parsed = grades.parse(post.grade)
    return parsed.level if parsed else None


def grade_outside(level: str, job: Job, profile: SearchProfile) -> str | None:
    """Why a graded post is outside the levels the profile asks for, or None."""
    taken_by = GRADE_TAKEN_BY.get(level)
    wanted = {lv.lower().strip() for lv in profile.seniority if lv.strip()}
    if taken_by is None or (level == "intern" and not wanted) or wanted & taken_by:
        return None
    grade = job.international.grade if job.international else level
    if level == "intern":
        return f"An internship, and your search isn't for one: {grade}"
    return f"Grade is more senior than your search: {grade}"


# What an international organisation calls technology work, in a title or a job family. Their
# titles rarely use a target's words — the UN hires a software engineer as an "Associate
# Information Systems Officer" — so for their posts, this stands in for the title (SRCH-34).
TECH_ROLE = re.compile(
    r"information (and (tele)?communications? )?technolog|information (management )?systems?|\bict\b|"
    r"telecommunications? technolog|software|developer|devops|devsecops|data engineer|data scien|"
    r"cyber\s?security|\bcloud\b|web develop|systems? (administrator|engineer|analyst)|"
    r"\bit (officer|assistant|specialist|analyst)\b|programmer|machine learning|\bai\b",
    re.I,
)
# The words a target title is about that make it technology work.
TECH_TARGET = {
    "software", "engineer", "data", "web", "backend", "frontend", "devops", "cloud", "security",
    "cyber", "network", "systems", "ml", "ai", "machine", "python", "java", "javascript", "platform",
    "infrastructure", "full", "stack", "application", "programmer",
}  # fmt: skip


def organisation_role_fits(job: Job, profile: SearchProfile) -> bool:
    """An international organisation's post is the kind of work the person wants (MATCH-01).

    A near miss is enough here — "Associate Data Scientist" against "Data Engineer" — and so is
    a technology role, by its title or its job family, when the person's targets are technology.
    The embedding pre-filter and the scoring cap still decide which of these are scored.
    """
    if near_miss(job.title, profile):
        return True
    targets = set().union(*(title_tokens(t) for t in profile.titles if t.strip())) if profile.titles else set()
    family = job.international.family if job.international else None
    return bool(targets & TECH_TARGET) and bool(TECH_ROLE.search(f"{job.title} {family or ''}"))


def accepted_level_words(profile: SearchProfile) -> set[str]:
    """Title words the profile has explicitly opted into, so they can't hide a job."""
    out: set[str] = set()
    for level in profile.seniority:
        out.update(LEVEL_ACCEPTS.get(level.lower().strip(), ()))
    return out


def wrong_location(job: Job, profile: SearchProfile) -> str | None:
    """Somewhere the person isn't looking — unless it's remote and they'll take remote.

    All three `remote` settings are answered here, which took a fix. `remote_only` already
    rejected a non-remote job, but `no_remote` rejected nothing: a remote job fell past both
    branches to the location check, and a posting whose location reads "Remote (London)"
    contains "London", so it was *kept* for someone who had said they don't want remote work.
    """
    where, _ = location_verdict(job, profile)
    return where


def location_verdict(job: Job, profile: SearchProfile) -> tuple[str | None, bool]:
    """`(where, unplaced)`: the place that hides this job, or None to keep it, and whether WERA
    couldn't tell which country that place is in.

    SRCH-11, **per country** (16 Nov). A posting is kept when any place it names is
    * one of the profile's cities, or a part of one (`CITY_AREAS`); or
    * in a target country, and the profile either names no city there or keeps its cities
      `first` rather than `only`.

    The country comes from `places.country_of`, which knows cities. Before it, a posting that
    named only its city matched no country: "Zürich" was hidden from a search of Switzerland,
    and Belfast and Bedford from one of the UK. And the cities were never scoped to their
    country — "London" in the profile still let "Birmingham, UK" through on the "uk" in it,
    while hiding "Bedford", which says no country at all.
    """
    if profile.remote == "remote_only":
        return (None if job.remote == "remote" else "not remote"), False
    if profile.remote == "no_remote" and job.remote == "remote":
        return "remote", False
    if job.remote == "remote":
        return None, False  # `remote: any`, and this one is remote — where it nominally sits is moot
    # SRCH-34: an internationally recruited post moves the person who takes it, so its duty station
    # is no reason to hide it; a locally recruited one (G and NO grades) is for residents or
    # nationals, and follows the countries. Automatic since 17 Nov, with no switch: whether one is
    # relevant is the title and grade rules' to say (`organisation_role_fits`, `grade_outside`),
    # and the CV's to rank — not where it is.
    post = job.international
    if post is not None and post.recruitment != "local":
        return None, False
    place = " ".join(filter(None, [job.location.city, job.location.country, job.location.raw])).lower()
    # "Hybrid", "Flexible", "Multiple locations": a working pattern, not a place, and nothing to
    # judge where the job is by. 21 jobs were hidden on 14 Nov as "Location isn't in your search:
    # Hybrid".
    if not NOT_A_PLACE.sub(" ", place).strip(" ,;/-·|()"):
        return None, False
    wanted = places.where(profile.countries, profile.locations)
    if not wanted.countries and not wanted.loose:
        return None, False  # nowhere named: nothing to hide on
    # The city part of each location: "London, UK" is London. Matching the whole string hid every
    # posting that wrote the country another way — "London, England, GBR" doesn't contain
    # "london, uk" — and found live, it had hidden twelve London jobs out of one search's thirty.
    cities = [c.lower() for c in [*wanted.loose, *(c for named in wanted.cities.values() for c in named)]]
    if any(c in place for c in cities):
        return None, False
    # A part of a city the posting names instead of the city: Octagon's "West End, England" was
    # hidden from a London search (14 Nov).
    if any(re.search(rf"(^|\W){re.escape(area)}(\W|$)", place) for c in cities for area in CITY_AREAS.get(c, ())):
        return None, False
    placed = False
    for one in places.split_places(job.location.raw or job.location.city or ""):
        found = places.country_of(one)
        code = (job.location.country or "").strip().upper()
        if not found and code in places.COUNTRIES:
            found = {code}
        placed = placed or bool(found)
        for country in found & set(wanted.countries):
            if profile.city_scope == "first" or not wanted.cities.get(country):
                return None, False
    return job.location.city or job.location.raw, not placed


NOT_A_PLACE = re.compile(
    r"\b(hybrid|remote|flexible|flexible working|multiple locations|various locations|"
    r"location flexible|in office|office based|on-?site|onsite|anywhere|tbc|n/a)\b",
    re.I,
)

# Districts a posting gives in place of its city. Only the places a job ad really writes on its
# own, and only for cities WERA's people search; a missing one costs a hidden job, an over-broad
# one a wrong-city job, so each is a name nothing else is called.
CITY_AREAS: dict[str, tuple[str, ...]] = {
    "london": (
        "west end",
        "city of london",
        "canary wharf",
        "shoreditch",
        "king's cross",
        "kings cross",
        "soho",
        "holborn",
        "farringdon",
        "southwark",
        "camden",
        "islington",
        "hammersmith",
        "stratford",
        "paddington",
        "white city",
        "battersea",
        "aldgate",
        "liverpool street",
        "old street",
        "westminster",
        "greater london",
    ),
    "manchester": ("salford", "media city", "mediacity", "spinningfields", "greater manchester"),
}


# A country's names as a posting would write them, so "London, UK" satisfies a GB target. A code
# with no entry is matched as itself, which is weak but honest — add it to `places.COUNTRIES`.
COUNTRY_ALIASES = {code: country.aliases for code, country in COUNTRIES.items()}


def too_old(job: Job, profile: SearchProfile, now: int) -> str | None:
    """Posted outside the window the profile asked for.

    `recency` used to be a Firecrawl `tbs` argument and nothing else — a hint to a search engine
    about what to rank, never a rule about what to keep. So a 30-day-old posting could come back
    from a "last 24 hours" search, and the watchlist and inbox channels never saw the setting at
    all because they don't go through Firecrawl. This is where it becomes a rule.

    A job whose date WERA doesn't have is **never** hidden on this rule. `postedAt` is often
    absent or approximate (MATCH-08), and hiding a job for having no date would quietly throw
    away every posting from a board that doesn't publish one.
    """
    window = RECENCY_MS.get(profile.recency)
    if window is None or not job.posted_at:
        return None
    # SRCH-34: an international organisation's post stays open to its stated deadline — four to
    # eight weeks is usual — and is not filled before it, which is the reason SRCH-24 keeps
    # board postings to three weeks. Hidden for its age, most open UN vacancies would never show.
    if job.international is not None and job.closes_at and job.closes_at[:10] >= iso(now)[:10]:
        return None
    try:
        posted = parse_ms(job.posted_at)
    except (ValueError, TypeError):
        return None
    age = now - posted
    if age <= window:
        return None
    # A date the source only guessed at (MATCH-08) gets a day of slack, so "about 7 days ago"
    # isn't hidden from a 7-day search by a rounding error in someone else's wording.
    if job.posted_precision == "approximate" and age <= window + DAY_MS:
        return None
    return f"{round(age / DAY_MS)} days old"


DAY_MS = 24 * 60 * 60 * 1000
RECENCY_MS = {"24h": DAY_MS, "7d": 7 * DAY_MS, "21d": 21 * DAY_MS}


# 20 Nov, live: "Junior Financial Analyst / Trader UK Work Visa Opportunity" was a trading
# "academy" selling a route to a Skilled Worker visa, with firm-allocated capital for those with a
# live trading track record. It scored 4.2, a pack was drafted for it, and its words — "live trading
# track record", "systematic trading strategies" — climbed Upskills' gaps. Not a job: hidden as
# "Not a job posting", which Upskills, the refilter and the dedupe already leave alone.
SCHEME = "Not a job posting: a paid trading scheme or a visa offer"
_VISA_SALE = re.compile(
    r"\b(?:work )?visa (?:opportunit|sponsorship opportunit|route|pathway|guaranteed)|\bsponsorship opportunit", re.I
)
_PAID = re.compile(
    # Fees the candidate pays — not a recruiter's "placement fees" or a client's "programme fees",
    # which an ordinary procurement or finance job describes (20 Nov).
    r"\b(?:training|course|registration|academy|trader) fees?\b|"
    r"\brefundable deposit\b|\bpay (?:for|towards) (?:your|the) (?:training|course|place)\b",
    re.I,
)
_ACADEMY = re.compile(
    r"\b(?:trading )?academy (?:pathway|route|programme|program)\b|\btrader (?:academy|training programme)\b", re.I
)
_FUNDED = re.compile(
    r"\bfirm[- ]allocated capital\b|\bfunded (?:trader|account)\b|\blive trading track record\b|\btrading capital\b", re.I
)


def scheme_reason(job: Job) -> str | None:
    """`SCHEME` when the job is an advert for a paid scheme or a visa rather than a job: a title
    selling a visa, a fee to take part, or a trading academy that hands out capital. Each signal is
    one a real employer's posting doesn't carry — "visa sponsorship available" is not a sale."""
    text = job.description_md or ""
    if _VISA_SALE.search(job.title) or _PAID.search(text) or (_ACADEMY.search(text) and _FUNDED.search(text)):
        return SCHEME
    return None


def hidden_reason(job: Job, profile: SearchProfile, now: int | None = None, *, places: bool = True) -> str | None:
    """Why this job shouldn't reach the shortlist, or None if it should.

    Checked in the order a person would read them, so the reason shown is the most obvious one.
    `places=False` leaves out the location rule alone (23 Nov): a preview the person read
    themselves is not hidden for where it is (MATCH-01's exemption), while every other rule holds.
    """
    if scheme := scheme_reason(job):
        return scheme
    term = excluded_term(job.title, profile)
    if term:
        return f"Title contains an excluded term: {term}"
    # SRCH-34: an international organisation's grade says the level outright, so it decides
    # instead of the title's words ("Head of Office" and "Associate Officer" both say little).
    level = grade_level(job)
    if level is not None:
        above = grade_outside(level, job, profile)
        if above:
            return above
    else:
        senior = too_senior(job.title, profile)
        if senior:
            return f"Title is more senior than your search: {senior}"
    # After seniority, not before: "Head of Data" is both off-target and too senior, and "more
    # senior than your search" is the sharper thing to be told — it means the work is right and
    # the level isn't. What's left here is the genuinely different job, where "not one of your
    # titles" is exactly the point.
    off_target = title_mismatch(job.title, profile)
    if off_target and job.international is not None and organisation_role_fits(job, profile):
        off_target = None
    if off_target:
        # A near miss says so, and only one that would otherwise have passed: shown first in the
        # hidden list, it is where "Find more" points once every search has been sent (SRCH-26).
        if (
            near_miss(job.title, profile)
            and not wrong_location(job, profile)
            and not too_old(job, profile, now if now is not None else now_ms())
        ):
            return f"{NEAR_MISS}: {job.title}"
        return f"{off_target}: {job.title}"
    where, unplaced = location_verdict(job, profile) if places else (None, False)
    if where:
        # A place no country could be read off is said so, apart from a place that is simply
        # elsewhere: the first is WERA not knowing, and worth a look in the hidden list.
        return f"{UNPLACED}: {where}" if unplaced else f"{ELSEWHERE}: {where}"
    # Last, because it's the only reason that stops being true on its own — a job hidden for its
    # age was once a job this person wanted, and that reads better after the reasons about fit.
    stale = too_old(job, profile, now if now is not None else now_ms())
    if stale:
        return f"Posted outside your {profile.recency} window: {stale}"
    return None


def apply(jobs: list[Job], profile: SearchProfile, now: int | None = None, *, places: bool = True) -> tuple[list[Job], list[Job]]:
    """Splits jobs into (kept, hidden), setting `status` and `hidden_reason` on the hidden ones.
    `places=False`: the location rule left out, for jobs the person asked to read (`hidden_reason`)."""
    kept: list[Job] = []
    hidden: list[Job] = []
    at = now if now is not None else now_ms()
    _warm([job.title for job in jobs], profile)
    for job in jobs:
        reason = hidden_reason(job, profile, at, places=places)
        if reason is None:
            kept.append(job)
            continue
        job.status, job.hidden_reason = "hidden", reason
        hidden.append(job)
    return kept, hidden


def is_place_reason(reason: str | None) -> bool:
    """A reason that is the location rule's: somewhere the person isn't looking, or nowhere WERA
    could place (`location_verdict`)."""
    return bool(reason) and reason.startswith((ELSEWHERE, UNPLACED))  # type: ignore[union-attr]


def only_place(job: Job, reason: str | None, profile: SearchProfile, now: int) -> bool:
    """Hidden by `reason` for where it is and nothing else (23 Nov, SRCH-32): every rule before the
    location rule passed to reach it, and the one after it — the age window — passes too. A preview
    like this is kept, as outside the person's places, rather than dropped."""
    return is_place_reason(reason) and too_old(job, profile, now) is None


def _warm(titles: list[str], profile: SearchProfile) -> None:
    """One embedding batch for every title the word rule won't take, before `close_in_meaning`
    asks about them one by one (a watched board's thousands of vacancies, 20 Nov)."""
    from ..nodes import prefilter

    wanted = [t for t in profile.titles if t.strip()]
    if wanted:
        prefilter.warm_titles([*wanted, *(t for t in titles if not matches_a_target(t, wanted))])

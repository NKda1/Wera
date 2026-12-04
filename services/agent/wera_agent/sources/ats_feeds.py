"""The watchlist: employers' own public job boards (ATS-01, ATS-03).

This is the best source WERA has. A board API is the employer publishing their own vacancies —
no scraping, no terms to accept, no key, and the job carries its real ATS identity, which makes
de-duplication exact rather than a guess (NORM-05).

Each vendor's shape was read from a live board rather than from documentation:

* Greenhouse `/v1/boards/{token}/jobs?content=true` → `{"jobs": [...]}`, HTML in `content`.
* Lever `/v0/postings/{token}?mode=json` → a bare list, plain text in `descriptionPlain`.
* Ashby `/posting-api/job-board/{token}` → `{"jobs": [...]}`, plain text in `descriptionPlain`.

A feed that won't answer costs that company's jobs for this run and nothing else: the others
still go through, and `closed_tokens` only reports a company whose feed *did* answer, so an
outage can never mark someone's jobs closed by mistake.
"""

import html
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any, NamedTuple

import httpx
import logfire

from ..clock import iso
from ..config import Company
from ..http import host_of, request
from ..schemas.jobs import Ats, InternationalPost, Location
from .provider_guard import Guard

GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
LEVER = "https://api.lever.co/v0/postings/{token}?mode=json"
ASHBY = "https://api.ashbyhq.com/posting-api/job-board/{token}"
RECRUITEE = "https://{token}.recruitee.com/api/offers/"
PERSONIO = "https://{token}.jobs.personio.de/xml"
WORKABLE = "https://apply.workable.com/api/v1/widget/accounts/{token}?details=true"
SMARTRECRUITERS = "https://api.smartrecruiters.com/v1/companies/{token}/postings?limit=100"
SMARTRECRUITERS_DETAIL = "https://api.smartrecruiters.com/v1/companies/{token}/postings/{id}"
TEAMTAILOR = "https://{token}.teamtailor.com/jobs.rss"
BAMBOOHR = "https://{token}.bamboohr.com/careers/list"
BAMBOOHR_DETAIL = "https://{token}.bamboohr.com/careers/{id}/detail"
# Feeds that are XML rather than JSON: the parser reads the text.
XML_VENDORS = frozenset({"personio", "teamtailor"})
# Vendors whose list has no descriptions: each posting's detail is fetched, up to this many per run, so
# one large company can't cost hundreds of requests in a single run.
DETAIL_VENDORS = frozenset({"smartrecruiters", "bamboohr"})
DETAIL_LIMIT = 25

TAGS = re.compile(r"<[^>]+>")
BLANKS = re.compile(r"\n{3,}")


@dataclass
class FeedJob:
    """One posting as its own board describes it, before WERA normalises anything."""

    ats: Ats
    title: str
    company: str
    location: Location
    apply_url: str
    description: str
    posted_at: str | None
    remote: str | None = None
    closes_at: str | None = None  # LIFE-02: the application deadline, when the board gives one
    international: InternationalPost | None = None  # SRCH-34


@dataclass
class FeedResult:
    jobs: list[FeedJob] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # Only companies whose feed actually answered, so an outage can't close a job (ATS-03).
    answered: set[str] = field(default_factory=set)
    # `vendor:board:job` for every job a board listed, read in full or not. An international
    # organisation's list is read whole but only the postings that pass the profile come back as
    # `jobs` (SRCH-34), so a job missing from `jobs` alone is not a job that closed.
    listed: set[str] = field(default_factory=set)
    # Boards a vendor's breaker held back this run (A5). They are not failures: nothing is counted against
    # them, and nothing is closed for them.
    skipped: set[str] = field(default_factory=set)


def html_to_text(raw: str | None) -> str:
    """Board descriptions arrive as HTML or as text; both end up as readable plain text.

    Unescaping comes first. Greenhouse sends its HTML escaped, so stripping tags before
    unescaping strips nothing and then reveals the markup — which is how `<div class=…>` ends
    up in a cover letter.
    """
    if not raw:
        return ""
    cleaned = html.unescape(raw)
    cleaned = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", cleaned)
    cleaned = re.sub(r"(?i)<br\s*/?>", "\n", cleaned)
    cleaned = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>", "\n", cleaned)
    cleaned = re.sub(r"(?i)<li[^>]*>", "- ", cleaned)
    cleaned = TAGS.sub("", cleaned)
    # A second pass: entities inside the markup are only reachable once the tags are gone.
    cleaned = html.unescape(cleaned).replace("\xa0", " ")
    return without_layout_lines(re.sub(r"[ \t]+", " ", cleaned))


def without_layout_lines(text: str) -> str:
    """Lines that are only a space, or the "- " of an empty list item, are layout: a rendered
    Gradcracker page came through as hundreds of them, which `BLANKS` can't see past."""
    lines = ("" if line.strip() in ("", "-") else line.strip() for line in text.split("\n"))
    return BLANKS.sub("\n\n", "\n".join(lines)).strip()


# A line of prose rather than a menu item: a sentence's worth of words, punctuated like one. The
# punctuation is what tells a sentence from a page title ("Broadcast and Media Systems Engineer
# Degree Apprenticeship - Level 6, Glasgow | BBC | Gradcracker" is fourteen words).
PROSE_WORDS = 10
SENTENCE = re.compile(r"[.!?:;](?:\s|$)")
# How many short lines must come before the first prose line for them to be navigation. A
# posting may open on a few facts ("Salary", "Location"); a site menu is dozens of lines — 48 on
# the Gradcracker pages that came through with theirs (12 Nov review).
CHROME_LINES = 12


def without_leading_chrome(text: str) -> str:
    """The page's text from where the posting starts, without the site's menus above it.

    A page read as text (`extract`'s model rung) keeps everything the site puts above the job: its
    own menus, an employer hub's tabs, a breadcrumb — 18 of 52 Gradcracker descriptions opened on
    ~48 lines of them. Those arrive as a long run of short lines before the first sentence, so a
    long run is dropped and a short one kept. Text with no prose line at all is returned as it came.

    Not used on Firecrawl's Markdown, which is already read with `only_main_content`: tried on
    the stored reads, it cut securityclearedjobs' facts line (employer, salary, closing date) and
    Amex's "this job is no longer available" — link-heavy Markdown is short lines that matter.
    Closed pages are caught before this runs (`extract._not_one_job`), on the whole page.
    """
    lines = text.split("\n")
    first = next((i for i, line in enumerate(lines) if len(line.split()) >= PROSE_WORDS and SENTENCE.search(line)), None)
    if first is None or sum(1 for line in lines[:first] if line.strip()) < CHROME_LINES:
        return text
    return "\n".join(lines[first:]).strip()


def _location(raw: str | None) -> Location:
    value = (raw or "").strip()
    if not value:
        return Location(raw="Not stated")
    # "New York City, NY; San Francisco, CA | New York City, NY" — the first entry is enough.
    first = re.split(r"[;|]", value)[0].strip()
    parts = [p.strip() for p in first.split(",") if p.strip()]
    city = parts[0] if parts else None
    country = parts[-1] if len(parts) > 1 else None
    return Location(city=city, country=country, raw=value)


def remote_mode(*hints: Any) -> str | None:
    blob = " ".join(str(h) for h in hints if h).lower()
    if "remote" in blob:
        return "remote"
    if "hybrid" in blob:
        return "hybrid"
    return "onsite" if "onsite" in blob or "on-site" in blob else None


def _greenhouse(company: Company, body: dict[str, Any]) -> list[FeedJob]:
    out = []
    for job in body.get("jobs") or []:
        job_id = str(job.get("id") or "")
        title = (job.get("title") or "").strip()
        if not job_id or not title:
            continue
        where = (job.get("location") or {}).get("name")
        out.append(
            FeedJob(
                ats=Ats(vendor="greenhouse", board_token=company.token, job_id=job_id),
                title=title,
                company=job.get("company_name") or company.name,
                location=_location(where),
                apply_url=job.get("absolute_url") or "",
                description=html_to_text(job.get("content")),
                posted_at=job.get("first_published") or job.get("updated_at"),
                remote=remote_mode(where),
            )
        )
    return out


def _lever_description(job: dict[str, Any]) -> str:
    """The whole posting. Lever keeps it in three parts: the description, then `lists` — each a
    heading and HTML ("Responsibilities", "Requirements") — then `additional`. Reading only the
    first left Intropic's jobs at 402–1,647 characters, and one of them with an empty
    `descriptionPlain` has nothing anywhere but its lists (checked live, 13 Nov)."""
    parts = [html_to_text(job.get("descriptionPlain") or job.get("description"))]
    for item in job.get("lists") or []:
        if not isinstance(item, dict):
            continue
        body = html_to_text(item.get("content"))
        if body:
            parts.append(f"{(item.get('text') or '').strip()}\n{body}".strip())
    parts.append(html_to_text(job.get("additionalPlain") or job.get("additional")))
    return "\n\n".join(p for p in parts if p)


def _lever(company: Company, body: list[dict[str, Any]]) -> list[FeedJob]:
    out = []
    for job in body or []:
        job_id = str(job.get("id") or "")
        title = (job.get("text") or "").strip()
        if not job_id or not title:
            continue
        categories = job.get("categories") or {}
        created = job.get("createdAt")
        out.append(
            FeedJob(
                ats=Ats(vendor="lever", board_token=company.token, job_id=job_id),
                title=title,
                company=company.name,
                location=_location(categories.get("location")),
                apply_url=job.get("hostedUrl") or job.get("applyUrl") or "",
                description=_lever_description(job),
                posted_at=iso(int(created)) if isinstance(created, int | float) else None,
                remote=remote_mode(job.get("workplaceType"), categories.get("location")),
            )
        )
    return out


def _ashby(company: Company, body: dict[str, Any]) -> list[FeedJob]:
    out = []
    for job in body.get("jobs") or []:
        job_id = str(job.get("id") or "")
        title = (job.get("title") or "").strip()
        if not job_id or not title or job.get("isListed") is False:
            continue
        out.append(
            FeedJob(
                ats=Ats(vendor="ashby", board_token=company.token, job_id=job_id),
                title=title,
                company=company.name,
                location=_location(job.get("location")),
                apply_url=job.get("jobUrl") or job.get("applyUrl") or "",
                description=html_to_text(job.get("descriptionPlain") or job.get("descriptionHtml")),
                posted_at=job.get("publishedAt"),
                remote="remote" if job.get("isRemote") else remote_mode(job.get("workplaceType"), job.get("location")),
            )
        )
    return out


def _recruitee(company: Company, body: dict[str, Any]) -> list[FeedJob]:
    out = []
    for offer in body.get("offers") or []:
        job_id = str(offer.get("id") or "")
        title = (offer.get("title") or "").strip()
        if not job_id or not title:
            continue
        place = ", ".join(p for p in [offer.get("city"), offer.get("country")] if p)
        out.append(
            FeedJob(
                ats=Ats(vendor="recruitee", board_token=company.token, job_id=job_id),
                title=title,
                company=company.name,
                location=Location(
                    city=offer.get("city") or None, country=offer.get("country_code") or None, raw=place or "Not stated"
                ),
                apply_url=offer.get("careers_apply_url") or offer.get("careers_url") or "",
                description=html_to_text(offer.get("description")),
                posted_at=offer.get("published_at"),
                remote="remote" if offer.get("remote") else None,
                closes_at=offer.get("close_at") or None,
            )
        )
    return out


def _personio(company: Company, text: str) -> list[FeedJob]:
    """Personio's public XML: one `position` per opening, with its description in `jobDescriptions`."""
    out = []
    for position in ET.fromstring(text).findall("position"):
        job_id = (position.findtext("id") or "").strip()
        title = (position.findtext("name") or "").strip()
        if not job_id or not title:
            continue
        office = (position.findtext("office") or "").strip()
        parts = [
            f"{item.findtext('name') or ''}\n{item.findtext('value') or ''}"
            for item in position.findall("jobDescriptions/jobDescription")
        ]
        out.append(
            FeedJob(
                ats=Ats(vendor="personio", board_token=company.token, job_id=job_id),
                title=title,
                company=company.name,
                location=_location(office or None),
                apply_url=f"https://{company.token}.jobs.personio.de/job/{job_id}",
                description=html_to_text("\n\n".join(parts)),
                posted_at=(position.findtext("createdAt") or None),
            )
        )
    return out


def _workable(company: Company, body: dict[str, Any]) -> list[FeedJob]:
    out = []
    for job in body.get("jobs") or []:
        shortcode = (job.get("shortcode") or "").strip()
        title = (job.get("title") or "").strip()
        if not shortcode or not title:
            continue
        place = ", ".join(p for p in [job.get("city"), job.get("state"), job.get("country")] if p)
        out.append(
            FeedJob(
                ats=Ats(vendor="workable", board_token=company.token, job_id=shortcode),
                title=title,
                company=company.name,
                location=_location(place or None),
                apply_url=job.get("url") or job.get("application_url") or "",
                description=html_to_text(job.get("description")),
                posted_at=job.get("published_on") or job.get("created_at"),
                remote="remote" if job.get("telecommuting") else None,
            )
        )
    return out


def _smartrecruiters(company: Company, body: dict[str, Any]) -> list[FeedJob]:
    """SmartRecruiters' list has no descriptions. `body["details"]` carries each fetched posting (by id)."""
    details = body.get("details") or {}
    out = []
    for item in body.get("content") or []:
        job_id = str(item.get("id") or "")
        title = (item.get("name") or "").strip()
        if not job_id or not title:
            continue
        ad = (details.get(job_id) or {}).get("jobAd") or {}
        sections = ad.get("sections") or {}
        text = "\n\n".join(
            html_to_text((sections.get(key) or {}).get("text"))
            for key in ("jobDescription", "qualifications")
            if sections.get(key)
        )
        where = item.get("location") or {}
        identifier = (item.get("company") or {}).get("identifier") or company.token
        out.append(
            FeedJob(
                ats=Ats(vendor="smartrecruiters", board_token=company.token, job_id=job_id),
                title=title,
                company=company.name,
                location=_location(
                    where.get("fullLocation") or ", ".join(p for p in [where.get("city"), where.get("country")] if p) or None
                ),
                apply_url=f"https://jobs.smartrecruiters.com/{identifier}/{job_id}",
                description=text,
                posted_at=item.get("releasedDate"),
                remote="remote" if where.get("remote") else None,
            )
        )
    return out


_TT = "{https://teamtailor.com/locations}"


def _teamtailor_place(item: ET.Element) -> str:
    """The first office an item names, as "city, country".

    3 Dec: this read the text of `tt:locations` itself, which is only the whitespace between its
    `tt:location` children, so every Teamtailor job said "Not stated" and the location filters hid
    them all (Stowe Family Law's eleven UK posts, for one). The city and country are a level down.
    """
    for loc in item.iter(f"{_TT}location"):
        parts = [" ".join((loc.findtext(f"{_TT}{tag}") or "").split()) for tag in ("city", "country")]
        if any(parts):
            return ", ".join(p for p in parts if p)
    return ""


def _teamtailor(company: Company, text: str) -> list[FeedJob]:
    """Teamtailor's RSS: one `item` per opening, with its description and location in the item."""
    out = []
    channel = ET.fromstring(text).find("channel")
    for item in channel.findall("item") if channel is not None else []:
        guid = (item.findtext("guid") or "").strip()
        title = (item.findtext("title") or "").strip()
        if not guid or not title:
            continue
        place = _teamtailor_place(item)
        posted = item.findtext("pubDate")
        try:
            posted = parsedate_to_datetime(posted).isoformat() if posted else None
        except (TypeError, ValueError):
            posted = None
        out.append(
            FeedJob(
                ats=Ats(vendor="teamtailor", board_token=company.token, job_id=guid),
                title=title,
                company=company.name,
                location=_location(place or None),
                apply_url=(item.findtext("link") or "").strip(),
                description=html_to_text(item.findtext("description")),
                posted_at=posted,
                remote=remote_mode(item.findtext("remoteStatus")),
            )
        )
    return out


def _bamboohr(company: Company, body: dict[str, Any]) -> list[FeedJob]:
    """BambooHR's careers list. `body["details"]` carries each fetched opening (by id), which has the description."""
    details = body.get("details") or {}
    out = []
    for opening in body.get("result") or []:
        job_id = str(opening.get("id") or "")
        title = (opening.get("jobOpeningName") or "").strip()
        if not job_id or not title:
            continue
        full = ((details.get(job_id) or {}).get("result") or {}).get("jobOpening") or {}
        where = opening.get("location") or {}
        place = ", ".join(p for p in [where.get("city"), where.get("state")] if p)
        out.append(
            FeedJob(
                ats=Ats(vendor="bamboohr", board_token=company.token, job_id=job_id),
                title=title,
                company=company.name,
                location=_location(place or None),
                apply_url=f"https://{company.token}.bamboohr.com/careers/{job_id}",
                description=html_to_text(full.get("description")),
                posted_at=full.get("datePosted"),
                remote="remote" if opening.get("isRemote") else None,
            )
        )
    return out


URLS = {
    "greenhouse": GREENHOUSE,
    "lever": LEVER,
    "ashby": ASHBY,
    "recruitee": RECRUITEE,
    "personio": PERSONIO,
    "workable": WORKABLE,
    "smartrecruiters": SMARTRECRUITERS,
    "teamtailor": TEAMTAILOR,
    "bamboohr": BAMBOOHR,
}

# Each system's public careers page for one employer: the page a person browses, not the API.
CAREERS = {
    "greenhouse": "https://job-boards.greenhouse.io/{token}",
    "lever": "https://jobs.lever.co/{token}",
    "ashby": "https://jobs.ashbyhq.com/{token}",
    "recruitee": "https://{token}.recruitee.com/",
    "personio": "https://{token}.jobs.personio.de/",
    "workable": "https://apply.workable.com/{token}/",
    "smartrecruiters": "https://jobs.smartrecruiters.com/{token}",
    "teamtailor": "https://{token}.teamtailor.com/jobs",
    "bamboohr": "https://{token}.bamboohr.com/careers",
}


def careers_url(ats: Any) -> str | None:
    """The employer's careers site for a job's `Ats`, or None when WERA doesn't know one.

    An international organisation's is its own host from config/organisations.yaml."""
    if ats is None:
        return None
    if ats.vendor in CAREERS:
        return CAREERS[ats.vendor].format(token=ats.board_token)
    from ..config import organisations_file

    org = next((o for o in organisations_file().organisations if o.id == ats.board_token), None)
    return f"https://{org.host}/" if org else None


PARSERS = {
    "greenhouse": _greenhouse,
    "lever": _lever,
    "ashby": _ashby,
    "recruitee": _recruitee,
    "personio": _personio,
    "workable": _workable,
    "smartrecruiters": _smartrecruiters,
    "teamtailor": _teamtailor,
    "bamboohr": _bamboohr,
}


def _with_details(company: Company, body: Any, guard: Guard | None = None) -> Any:
    """For a vendor whose list lacks descriptions, fetch each posting's detail (up to DETAIL_LIMIT) into
    `body["details"]`. A posting whose detail doesn't answer keeps its place with an empty description."""
    if company.vendor not in DETAIL_VENDORS or not isinstance(body, dict):
        return body
    if company.vendor == "smartrecruiters":
        ids = [str(item.get("id")) for item in body.get("content") or []][:DETAIL_LIMIT]
        url = SMARTRECRUITERS_DETAIL
    else:
        ids = [str(item.get("id")) for item in body.get("result") or []][:DETAIL_LIMIT]
        url = BAMBOOHR_DETAIL
    details: dict[str, Any] = {}
    for job_id in ids:
        try:
            if guard is not None:
                guard.pace(host_of(url))
            response = request("GET", url.format(token=company.token, id=job_id))
            response.raise_for_status()
            details[job_id] = response.json()
        except Exception:  # noqa: BLE001 — one detail missing leaves that posting without a description
            continue
    return {**body, "details": details}


class Fetched(NamedTuple):
    """One board's read: its jobs, or why it gave none; `paused` when the vendor's breaker held it back."""

    jobs: list[FeedJob]
    error: str | None = None
    paused: bool = False


def shared_redis() -> Any | None:
    """The Redis every process shares, for the board cache, host pace and breakers. None without one (tests,
    demo mode, a Redis that is down): then every board is fetched, as before, with nothing shared."""
    try:
        from .targets import connect

        return connect()
    except Exception:  # noqa: BLE001 — without Redis a board is simply fetched again
        return None


def _answer(company: Company, guard: Guard) -> tuple[Any | None, str | None, bool]:
    """A board's raw answer: from the shared cache when an account fetched it within a day, else one request.

    The vendor's breaker (`guard.open_for`) holds the board back while it is open, and a 429 or a
    5xx counts against the vendor; a board that is simply gone (a 404) is that board's own failure and
    counts against nothing else. Only an answer is cached (A5)."""
    cached = guard.board_answer(company.vendor, company.token)
    if cached is not None:
        return cached, None, False
    if seconds := guard.open_for():
        return None, f"{company.name}: its {company.vendor} board is paused for {seconds}s after repeated failures", True
    url = URLS[company.vendor].format(token=company.token)
    didnt = f"{company.name}: its {company.vendor} board didn't answer"
    try:
        guard.pace(host_of(url))
        response = request("GET", url)
    except httpx.HTTPError as exc:
        guard.failed(type(exc).__name__)
        logfire.warn("{vendor} feed for {company} didn't answer", vendor=company.vendor, company=company.name)
        return None, f"{didnt} ({type(exc).__name__})", False
    if response.status_code == 429:
        guard.trip("HTTP 429")
        return None, f"{didnt} (HTTP 429)", False
    if response.status_code >= 500:
        guard.failed(f"HTTP {response.status_code}")
        return None, f"{didnt} (HTTP {response.status_code})", False
    try:
        response.raise_for_status()
        body = response.text if company.vendor in XML_VENDORS else response.json()
        body = _with_details(company, body, guard)
    except Exception as exc:  # noqa: BLE001 — one board being down is not the run failing
        logfire.warn("{vendor} feed for {company} didn't answer", vendor=company.vendor, company=company.name)
        return None, f"{didnt} ({type(exc).__name__})", False
    guard.remember_board(company.vendor, company.token, body)
    return body, None, False


def fetch_one(company: Company, *, redis: Any | None = None) -> Fetched:
    """One company's open jobs, through the shared board cache, the host's pace and the vendor's breaker.

    `redis=None` means no shared state: the board is fetched as it always was. Callers that want the
    sharing pass the shared client (`shared_redis()`)."""
    guard = Guard(redis, f"ats-{company.vendor}")
    body, error, paused = _answer(company, guard)
    if error:
        return Fetched([], error, paused)
    try:
        return Fetched(PARSERS[company.vendor](company, body))
    except Exception:  # noqa: BLE001 — a shape WERA doesn't recognise is the same as no jobs
        logfire.warn("{vendor} feed for {company} had an unexpected shape", vendor=company.vendor, company=company.name)
        return Fetched([], f"{company.name}: its {company.vendor} board returned something WERA couldn't read")


def fetch_company(company: Company) -> tuple[list[FeedJob], str | None]:
    """One company's open jobs, or a short reason why not. Not shared: discovery confirms a board on its own."""
    got = fetch_one(company)
    return got.jobs, got.error


def fetch_all(
    companies: list[Company], *, on_read: Callable[[int, int, str], None] | None = None, redis: Any | None = None
) -> FeedResult:
    """Every watched company, one at a time. Public boards are small and this runs daily.
    `on_read(done, total, sentence)` is told each one as it answers, for the run's progress.

    A board another account already fetched today is read from the shared cache (A5), so two accounts
    watching one employer are one request, not two."""
    redis = shared_redis() if redis is None else redis
    result = FeedResult()
    for number, company in enumerate(companies, 1):
        got = fetch_one(company, redis=redis)
        if on_read is not None:
            said = "didn't answer" if got.error else f"{len(got.jobs)} open {'job' if len(got.jobs) == 1 else 'jobs'}"
            on_read(number, len(companies), f"{company.name} · {said} ({number} of {len(companies)})")
        key = f"{company.vendor}:{company.token}"
        if got.error:
            result.errors.append(got.error)
            if got.paused:
                result.skipped.add(key)
            continue
        result.answered.add(key)
        result.jobs.extend(got.jobs)
    return result


def board_company(board: str) -> Company | None:
    """`"greenhouse:acme"` → a provisional `Company` good enough to fetch its feed.

    The same trick `ats_discovery.confirm` uses: a feed fetch only needs a vendor and a token,
    and the employer's real name is irrelevant to asking whether a job id is still listed.
    """
    vendor, _, token = board.partition(":")
    if vendor not in URLS or not token:
        return None
    return Company(name=token, vendor=vendor, token=token)  # type: ignore[arg-type]


def fetch_boards(boards: Iterable[str], *, limit: int, redis: Any | None = None) -> FeedResult:
    """ATS-06: any board a stored job names, whether or not anybody is watching it.

    ATS-03 could only ever close a job whose employer was in `companies.yaml`, because
    `fetch_all` is handed the watchlist. A job resolved to an employer's own board through an
    email alert or a manual import was therefore uncloseable — WERA had the one identity that
    makes closure free and never used it.

    **One fetch per board, not per job.** Deduping the `vendor:token` set before fetching is the
    whole optimisation: thirty jobs at one employer is one request, which is what makes a daily
    sweep over a few hundred jobs free rather than rude. `limit` bounds a database with hundreds
    of distinct employers, so the ordering the caller passes in decides who gets checked.

    A board that errors is simply absent from `answered`, so `closed_tokens` closes nothing for
    it — fail-safe by construction, including for the vanity tokens `resolve.ats_from_url`
    sometimes produces.
    """
    redis = shared_redis() if redis is None else redis
    result = FeedResult()
    seen: set[str] = set()
    for board in boards:
        if len(seen) >= limit:
            break
        if board in seen:
            continue
        seen.add(board)
        company = board_company(board)
        if company is None:
            continue
        got = fetch_one(company, redis=redis)
        if got.error:
            result.errors.append(got.error)
            if got.paused:
                result.skipped.add(board)
            continue
        result.answered.add(board)
        result.jobs.extend(got.jobs)
    return result


def closed_tokens(result: FeedResult, known: dict[str, Ats]) -> list[str]:
    """ATS-03: job ids that have gone from a feed that answered.

    `known` maps a job id to the ATS identity WERA stored for it. A company whose board failed
    this run is skipped entirely — absence of evidence isn't evidence the job closed.
    """
    seen = {f"{j.ats.vendor}:{j.ats.board_token}:{j.ats.job_id}" for j in result.jobs} | result.listed
    gone = []
    for job_id, ats in known.items():
        board = f"{ats.vendor}:{ats.board_token}"
        if board in result.answered and f"{board}:{ats.job_id}" not in seen:
            gone.append(job_id)
    return gone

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

8 Dec (M33): every posting of every board, and three more vendors. SmartRecruiters is read page by
page to its `totalFound` (it was its first 100); a caller that already holds some postings' text
(`known`) has details fetched only for the rest. Pinpoint, Gem and Polymer publish documented public
APIs and are read like the nine; any vendor can be switched off in `config/wera.yaml` `ats_vendors`
(`vendor_allowed`). A list cut short by a page cap is marked `truncated`, and nothing is closed for
it (`FeedResult.partial`). 14 Dec: Workday, Rippling, Breezy and Manatal employer boards were removed
(their terms don't allow commercial use); the organisations' own Workday sites (SRCH-34) stay.
"""

import html
import re
import time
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
# 8 Dec (M33): documented, keyless board APIs.
PINPOINT = "https://{token}.pinpointhq.com/postings.json"
GEM = "https://api.gem.com/job_board/v0/{token}/job_posts/"
POLYMER = "https://api.polymer.co/v1/hire/organizations/{token}/jobs"
POLYMER_DETAIL = "https://api.polymer.co/v1/hire/organizations/{token}/jobs/{id}"
# Feeds that are XML rather than JSON: the parser reads the text.
XML_VENDORS = frozenset({"personio", "teamtailor"})
# Vendors whose list has no descriptions: each posting's detail is fetched, up to this many per run, so
# one large company can't cost hundreds of requests in a single run.
DETAIL_VENDORS = frozenset({"smartrecruiters", "bamboohr", "polymer"})
DETAIL_LIMIT = 25
# 8 Dec (M33): when the caller says which postings it already holds (`known`, the crawler), details are
# fetched for the others only, so the 25 goes; this bounds one read of a board seen for the first time.
NEW_DETAIL_LIMIT = 500
# Pages read per board at most, by vendor. A list cut at its cap is `truncated`, and closes nothing.
SMARTRECRUITERS_PAGE = 100
WORKDAY_PAGE = 20  # Workday refuses a bigger page (the organisations on Workday, SRCH-34)
MAX_PAGES = {"smartrecruiters": 20, "workday": 50, "polymer": 20}
# The longest a 429's `Retry-After` is waited out before the one retry (`_patient`).
RETRY_AFTER_MAX_SECONDS = 10.0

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
    # 8 Dec (M33): boards that answered, but whose list a page cap cut short. Their jobs count; nothing is
    # closed for them, since a posting past the cap was not read rather than gone.
    partial: set[str] = field(default_factory=set)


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
    # 8 Dec (M33): `on_site` (Pinpoint) and Gem's `in_office` read as on-site too.
    blob = " ".join(str(h) for h in hints if h).lower().replace("_", "-")
    if "remote" in blob:
        return "remote"
    if "hybrid" in blob:
        return "hybrid"
    return "onsite" if "onsite" in blob or "on-site" in blob or "in-office" in blob else None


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


# ---------------------------------------------------------------------------------------------------
# 8 Dec (M33): seven more vendors. Each reads defensively — a field a board leaves out is simply
# missing — since four of them document nothing and a shape can move under us.


def _rows(body: Any, *keys: str) -> list[dict[str, Any]]:
    """The postings in a list answer: a bare list, or the first of `keys` that holds one."""
    if isinstance(body, list):
        rows = body
    elif isinstance(body, dict):
        rows = next((body[k] for k in keys if isinstance(body.get(k), list)), [])
    else:
        rows = []
    return [r for r in rows if isinstance(r, dict)]


def _label(value: Any, *keys: str) -> str:
    """A field that is text, or an object naming itself under one of `keys` (`{"label": "Engineering"}`)."""
    if isinstance(value, dict):
        return next((str(value[k]).strip() for k in keys if value.get(k)), "")
    return str(value or "").strip()


def _joined(*parts: Any) -> str:
    return ", ".join(p for p in (_label(x, "name", "label") for x in parts) if p)


def _sections(*pairs: tuple[str, Any]) -> str:
    """Headed HTML sections as one text: `("Benefits", "<ul>…</ul>")`, the heading left off when empty."""
    out = []
    for heading, raw in pairs:
        text = html_to_text(raw)
        if text:
            out.append(f"{heading}\n{text}" if heading else text)
    return "\n\n".join(out)


def _day(raw: Any) -> str | None:
    text = str(raw or "").strip()
    return text[:10] if re.match(r"\d{4}-\d{2}-\d{2}", text) else None


def _pinpoint_pay(job: dict[str, Any]) -> str:
    """The salary a Pinpoint posting shows, as its own line, or "" when it hides it or has none."""
    if job.get("compensation_visible") is False:
        return ""
    if text := _label(job.get("compensation")):
        return text
    low, high = job.get("compensation_minimum"), job.get("compensation_maximum")
    if not isinstance(low, int | float) and not isinstance(high, int | float):
        return ""
    span = "–".join(f"{v:,.0f}" for v in (low, high) if isinstance(v, int | float))
    per = _label(job.get("compensation_frequency"))
    return " ".join(p for p in (_label(job.get("compensation_currency")), span, f"a {per}" if per else "") if p)


def _pinpoint(company: Company, body: Any) -> list[FeedJob]:
    """Pinpoint's `postings.json`: `{"data": [...]}`, the description in HTML parts, pay in its own fields,
    and no posted date (it gives a closing date, `deadline_at`, when there is one)."""
    out = []
    for job in _rows(body, "data", "postings"):
        job_id = str(job.get("id") or "")
        title = (job.get("title") or "").strip()
        if not job_id or not title:
            continue
        where = job.get("location") or {}
        place = (
            _joined(where.get("city"), where.get("province"), where.get("country")) or _label(where.get("name"))
            if isinstance(where, dict)
            else _label(where)
        )
        text = _sections(
            ("", job.get("description")),
            ("Key responsibilities", job.get("key_responsibilities")),
            ("Skills, knowledge and expertise", job.get("skills_knowledge_expertise")),
            ("Benefits", job.get("benefits")),
        )
        if pay := _pinpoint_pay(job):
            text = f"{text}\n\nSalary: {pay}".strip()
        path = job.get("path") or f"/en/postings/{job_id}"
        out.append(
            FeedJob(
                ats=Ats(vendor="pinpoint", board_token=company.token, job_id=job_id),
                title=title,
                company=company.name,
                location=_location(place or None),
                apply_url=job.get("url") or f"https://{company.token}.pinpointhq.com{path}",
                description=text,
                posted_at=None,
                remote=remote_mode(job.get("workplace_type"), job.get("workplace_type_text"), place),
                closes_at=_day(job.get("deadline_at")),
            )
        )
    return out


def _gem(company: Company, body: Any) -> list[FeedJob]:
    """Gem's job board API: a list of posts shaped much like Greenhouse's, with `content_plain` beside the
    HTML `content`, and `location_type` (remote, hybrid, in_office)."""
    out = []
    for job in _rows(body, "job_posts", "jobs", "data"):
        job_id = str(job.get("id") or "")
        title = (job.get("title") or "").strip()
        if not job_id or not title:
            continue
        place = _label(job.get("location"), "name")
        if not place:
            office = next((o for o in job.get("offices") or [] if isinstance(o, dict)), {})
            place = _label(office.get("location"), "name") or _label(office.get("name"))
        out.append(
            FeedJob(
                ats=Ats(vendor="gem", board_token=company.token, job_id=job_id),
                title=title,
                company=company.name,
                location=_location(place or None),
                apply_url=job.get("absolute_url") or f"https://jobs.gem.com/{company.token}/{job_id}",
                description=html_to_text(job.get("content_plain") or job.get("content")),
                posted_at=job.get("first_published_at") or job.get("updated_at"),
                remote=remote_mode(job.get("location_type"), place),
            )
        )
    return out


def _unwrapped(detail: Any) -> dict[str, Any]:
    """A detail answer's posting, whether it comes bare or wrapped (`{"job": {...}}`)."""
    if not isinstance(detail, dict):
        return {}
    inner = next((detail[k] for k in ("job", "data", "item") if isinstance(detail.get(k), dict)), None)
    return inner if inner is not None else detail


def _polymer(company: Company, body: Any) -> list[FeedJob]:
    """Polymer's list (`items`, read page by page) with each posting's detail in `body["details"]`, which
    is where its description is. A posting whose detail didn't answer keeps its place with no description."""
    details = body.get("details") or {} if isinstance(body, dict) else {}
    out = []
    for item in _rows(body, "items", "jobs", "data", "results"):
        job_id = str(item.get("id") or "")
        full = {**item, **_unwrapped(details.get(job_id))}
        title = (full.get("title") or "").strip()
        if not job_id or not title:
            continue
        place = _label(full.get("display_location") or full.get("location"), "name", "label") or _joined(
            full.get("city"), full.get("state"), full.get("country")
        )
        out.append(
            FeedJob(
                ats=Ats(vendor="polymer", board_token=company.token, job_id=job_id),
                title=title,
                company=_label(full.get("organization_name")) or company.name,
                location=_location(place or None),
                apply_url=full.get("job_post_url") or full.get("url") or f"https://jobs.polymer.co/{company.token}/{job_id}",
                description=html_to_text(full.get("description") or full.get("description_html")),
                posted_at=full.get("published_at") or full.get("created_at"),
                remote=remote_mode(full.get("remoteness_pretty") or full.get("remoteness"), full.get("location_type"), place),
            )
        )
    return out


def workday_posted(raw: object) -> str | None:
    """'Posted Today', 'Posted 3 Days Ago' → a date; 'Posted 30+ Days Ago' → unknown until the
    posting itself is read (its `startDate`). For the organisations on Workday (SRCH-34)."""
    from datetime import UTC, datetime, timedelta

    text = str(raw or "").lower()
    today = datetime.now(UTC).date()
    if "today" in text:
        return today.isoformat()
    if "yesterday" in text:
        return (today - timedelta(days=1)).isoformat()
    found = re.search(r"(\d+)\s+days? ago", text)
    return (today - timedelta(days=int(found.group(1)))).isoformat() if found and "+" not in text else None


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
    "pinpoint": PINPOINT,
    "gem": GEM,
    "polymer": POLYMER,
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
    "pinpoint": "https://{token}.pinpointhq.com/",
    "gem": "https://jobs.gem.com/{token}",
    "polymer": "https://jobs.polymer.co/{token}",
}


def careers_url(ats: Any) -> str | None:
    """The employer's careers site for a job's `Ats`, or None when WERA doesn't know one.

    An international organisation's is its own host from config/organisations.yaml (its posts carry
    `workday`, or its platform, with the organisation's id)."""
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
    "pinpoint": _pinpoint,
    "gem": _gem,
    "polymer": _polymer,
}


def _switches() -> dict[str, Any]:
    """config/wera.yaml `ats_vendors` (8 Dec, M33). Read at each check, so a change needs no restart."""
    from ..config import wera

    return wera().ats_vendors


def vendor_refusal(vendor: str) -> str | None:
    """Why WERA may not read this vendor's boards, or None when it may (8 Dec, M33; the SRCH-34 rule).

    A vendor WERA has a reader for is read unless switched off. 14 Dec: one it has none for — a board
    stored before Workday, Rippling, Breezy and Manatal were removed — is never read."""
    if vendor not in URLS:
        return f"WERA has no reader for {vendor} boards"
    switch = _switches().get(vendor)
    if switch is not None and not switch.enabled:
        return f"{vendor} boards are switched off in config/wera.yaml ats_vendors"
    return None


def vendor_allowed(vendor: str) -> bool:
    """Whether a board of this vendor may be fetched, watched or adopted (`vendor_refusal`)."""
    return vendor_refusal(vendor) is None


def is_board(vendor: Any, token: Any) -> bool:
    """A board WERA has a feed for, with a token its feed takes. An international organisation's posts
    carry `workday` with the organisation's id (SRCH-34), which no employer feed reads."""
    return vendor in URLS and isinstance(token, str) and bool(token.strip())


def list_url(company: Company) -> str:
    """The address a board's list is read from — and the host it is paced on."""
    return URLS[company.vendor].format(token=company.token)


# 8 Dec (M32/M33): how a board's request is sent — paced for its host, then the request itself.
# One argument shape for every vendor's fetcher, so the watchlist (paced by `Guard.pace`) and the
# crawler (paced by its own rate limiter) share every fetcher and parser.
Get = Callable[..., httpx.Response]
# Whether the caller would keep a posting, read from its list entry alone (14 Dec): the watchlist's filters.
# Falsy is "no"; among the rest, a higher answer is read first (a kept job before a near miss).
Wanted = Callable[[FeedJob], int]


def paced(guard: Guard | None) -> Get:
    """`request`, waiting first for the host's turn when there is a guard to ask."""

    def get(method: str, url: str, **kwargs: Any) -> httpx.Response:
        if guard is not None:
            guard.pace(host_of(url))
        return request(method, url, **kwargs)

    return get


_pause = time.sleep  # between list pages, and before a 429's one retry; the tests replace it


def _retry_after(response: Any) -> float:
    try:
        seconds = float(getattr(response, "headers", {}).get("retry-after") or 2)
    except (TypeError, ValueError):
        seconds = 2.0
    return min(max(seconds, 0.0), RETRY_AFTER_MAX_SECONDS)


def _patient(get: Get, method: str, url: str, **kwargs: Any) -> httpx.Response:
    """One request, asked once more after a 429 when its `Retry-After` has passed (waiting at most
    `RETRY_AFTER_MAX_SECONDS`). A second refusal raises, which trips the vendor's breaker (`fetch_body`).
    For the paged and per-posting reads (8 Dec, M33), where one 429 would otherwise cost the whole board."""
    response = get(method, url, **kwargs)
    if response.status_code == 429:
        _pause(_retry_after(response))
        response = get(method, url, **kwargs)
    response.raise_for_status()
    return response


def _detail_url(company: Company) -> Callable[[str], str]:
    template = {"smartrecruiters": SMARTRECRUITERS_DETAIL, "bamboohr": BAMBOOHR_DETAIL, "polymer": POLYMER_DETAIL}[company.vendor]
    return lambda job_id: template.format(token=company.token, id=job_id)


def details_for(company: Company, ids: Iterable[str], get: Get) -> dict[str, Any]:
    """8 Dec (M33): each posting's detail, by its posting id, for a vendor whose list lacks descriptions
    (`DETAIL_VENDORS`).

    A detail that doesn't answer is left out, so its posting keeps its place with no description. A 429
    that outlasts one wait stops the asking: the rest are still new on the next read."""
    url = _detail_url(company)
    details: dict[str, Any] = {}
    for key in ids:
        try:
            details[key] = _patient(get, "GET", url(key)).json()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429:
                break
            continue
        except Exception:  # noqa: BLE001 — one detail missing leaves that posting without a description
            continue
    return details


def _detail_keys(vendor: str, body: dict[str, Any]) -> list[tuple[str, str]]:
    """`(posting id, what its detail is fetched by)` for each posting a list answer holds."""
    key = {"smartrecruiters": "content", "bamboohr": "result", "polymer": "items"}[vendor]
    return [(i, i) for row in _rows(body, key) if (i := str(row.get("id") or ""))]


def _with_details(company: Company, body: Any, get: Get, known: set[str] | None = None, wanted: Wanted | None = None) -> Any:
    """For a vendor whose list lacks descriptions, fetch postings' details into `body["details"]`: the
    first DETAIL_LIMIT — or, when the caller says which postings' text it already holds (`known`, posting
    ids), every other one, up to NEW_DETAIL_LIMIT (8 Dec). A posting whose detail doesn't answer, or that
    is in `known`, keeps its place with no description; the caller keeps the text it has.

    14 Dec: with `wanted` (the watchlist's own filters), only the postings it would keep, up to
    DETAIL_LIMIT, and none whose detail `body` already carries — so a board from the shared cache is
    topped up with what this account wants rather than read again. A board of 700 postings had its first
    25 details fetched whatever they were, at one request a second, while the filters hid all but one."""
    if company.vendor not in DETAIL_VENDORS or not isinstance(body, dict):
        return body
    have: dict[str, Any] = dict(body.get("details") or {})
    if wanted is not None:
        rank = {job.ats.job_id: wanted(job) for job in parse(company, {**body, "details": {}})}
        held = have.keys() | (known or set())
        pairs = [(job_id, key) for job_id, key in _detail_keys(company.vendor, body) if rank.get(job_id) and job_id not in held]
        keys = [key for _job_id, key in sorted(pairs, key=lambda pair: -rank[pair[0]])][:DETAIL_LIMIT]
        return {**body, "details": {**have, **details_for(company, keys, get)}} if keys else body
    keys = [key for job_id, key in _detail_keys(company.vendor, body) if known is None or job_id not in known]
    keys = keys[: DETAIL_LIMIT if known is None else NEW_DETAIL_LIMIT]
    return {**body, "details": details_for(company, keys, get)}


def _one_list(company: Company, get: Get, known: set[str] | None = None, wanted: Wanted | None = None) -> Any:
    """The usual board: one GET of its list (`URLS`), then any per-posting details."""
    response = get("GET", URLS[company.vendor].format(token=company.token))
    response.raise_for_status()
    body = response.text if company.vendor in XML_VENDORS else response.json()
    return _with_details(company, body, get, known, wanted)


def _marked(body: dict[str, Any], whole: bool) -> dict[str, Any]:
    """A paged list's answer, marked `truncated` when a page cap stopped it before its end."""
    return body if whole else {**body, "truncated": True}


def complete(body: Any) -> bool:
    """Whether a board's answer is its whole list, so a posting missing from it has closed (ATS-03)."""
    return not (isinstance(body, dict) and body.get("truncated"))


def _next_page(first: str, following: Any, host: str) -> str | None:
    """The next page a list names: a page number, a path, or a full URL on the vendor's own host.
    Anything else is None, and the list is read no further."""
    if isinstance(following, int) or (isinstance(following, str) and following.isdigit()):
        return f"{first}?page={int(following)}"
    if isinstance(following, str) and following.startswith("/"):
        return f"https://{host}{following}"
    if isinstance(following, str) and host_of(following) == host and following.startswith("https://"):
        return following
    return None


def _smartrecruiters_pages(company: Company, get: Get, known: set[str] | None = None, wanted: Wanted | None = None) -> Any:
    """Every SmartRecruiters posting, `SMARTRECRUITERS_PAGE` at a time by `offset` until `totalFound` (it
    read only the first 100 until 8 Dec), then the details (`_with_details`)."""
    first = SMARTRECRUITERS.format(token=company.token)
    rows: dict[str, dict[str, Any]] = {}
    total, whole = 0, False
    for page in range(MAX_PAGES["smartrecruiters"]):
        body = _patient(get, "GET", f"{first}&offset={page * SMARTRECRUITERS_PAGE}").json()
        batch = _rows(body, "content")
        total = max(total, int(body.get("totalFound") or 0))
        for row in batch:
            rows.setdefault(str(row.get("id")), row)
        if len(batch) < SMARTRECRUITERS_PAGE or (page + 1) * SMARTRECRUITERS_PAGE >= total:
            whole = True
            break
    body = _marked({"content": list(rows.values()), "totalFound": total}, whole)
    return _with_details(company, body, get, known, wanted)


def workday_postings(base: str, get: Get, *, max_pages: int | None = None) -> tuple[list[dict[str, Any]], bool]:
    """Every row a Workday site lists, `WORKDAY_PAGE` a POST until its `total`, and whether that was all.

    Workday gives `total` on the first page and can give 0 after, so the largest seen is kept. Used by
    the organisations on Workday (SRCH-34), which read `/wday/cxs/{tenant}/{site}/jobs`."""
    rows: list[dict[str, Any]] = []
    total = 0
    for page in range(max_pages or MAX_PAGES["workday"]):
        offset = page * WORKDAY_PAGE
        asked = {"appliedFacets": {}, "limit": WORKDAY_PAGE, "offset": offset, "searchText": ""}
        body = _patient(get, "POST", f"{base}/jobs", json=asked).json()
        batch = _rows(body, "jobPostings")
        total = max(total, int(body.get("total") or 0))
        rows += batch
        if not batch or offset + WORKDAY_PAGE >= total:
            return rows, True
    return rows, False


def _polymer_pages(company: Company, get: Get, known: set[str] | None = None, wanted: Wanted | None = None) -> Any:
    """Polymer's list, page by page while `meta.next_page` names another, then each posting's detail,
    where its description is. A 429 is waited out once (`_patient`)."""
    first = POLYMER.format(token=company.token)
    url: str | None = first
    rows: dict[str, dict[str, Any]] = {}
    whole = False
    for _ in range(MAX_PAGES["polymer"]):
        body = _patient(get, "GET", url).json()
        for row in _rows(body, "items", "jobs", "data", "results"):
            rows.setdefault(str(row.get("id")), row)
        following = (body.get("meta") or {}).get("next_page") if isinstance(body, dict) else None
        if not following:
            whole = True
            break
        if (url := _next_page(first, following, "api.polymer.co")) is None:
            break
    return _with_details(company, _marked({"items": list(rows.values())}, whole), get, known, wanted)


# 8 Dec (M33): a vendor whose board takes more than one GET of one URL — pages, a POST, a detail per
# posting — registers its own fetcher here: `(company, get, known=None) -> body`, raising
# `httpx.HTTPError` (a `HTTPStatusError` for a refusal) as `_one_list` does. Unlisted vendors use
# `_one_list`. `known` is the posting ids whose text the caller already holds (`_with_details`).
FETCHERS: dict[str, Callable[..., Any]] = {
    "smartrecruiters": _smartrecruiters_pages,
    "polymer": _polymer_pages,
}


class Fetched(NamedTuple):
    """One board's read: its jobs, or why it gave none; `paused` when the vendor's breaker held it back
    (or `ats_vendors` holds the vendor back, 8 Dec); `complete` false when a page cap cut the list short."""

    jobs: list[FeedJob]
    error: str | None = None
    paused: bool = False
    complete: bool = True


def shared_redis() -> Any | None:
    """The Redis every process shares, for the board cache, host pace and breakers. None without one (tests,
    demo mode, a Redis that is down): then every board is fetched, as before, with nothing shared."""
    try:
        from .targets import connect

        return connect()
    except Exception:  # noqa: BLE001 — without Redis a board is simply fetched again
        return None


class Body(NamedTuple):
    """One board's raw answer, or why there is none; `paused` when the vendor's breaker held it back."""

    body: Any | None
    error: str | None = None
    paused: bool = False


def fetch_body(
    company: Company,
    guard: Guard,
    *,
    get: Get | None = None,
    cache: bool = True,
    known: set[str] | None = None,
    wanted: Wanted | None = None,
) -> Body:
    """A board's raw answer: from the shared cache when an account fetched it within a day, else fetched.

    The vendor's breaker (`guard.open_for`) holds the board back while it is open, and a 429 or a
    5xx counts against the vendor; a board that is simply gone (a 404) is that board's own failure and
    counts against nothing else. Only an answer is cached (A5). `get` sends the requests — paced by
    the guard unless the caller paces them itself (the crawler, 8 Dec) — and `cache=False` neither
    reads nor writes the shared cache.

    8 Dec (M33): a vendor `ats_vendors` holds back is refused before anything is asked, as `paused` so
    it is no board's failure. `known` (posting ids whose text the caller holds) fetches details for the
    other postings only; an answer read that way lacks the known ones' text, so it is never cached.

    14 Dec: `wanted` fetches details only for the postings the caller would keep (`_with_details`). A
    cached answer is topped up with the ones it lacks and cached again, so the details every account
    wanted build up in the one answer instead of each account reading the board afresh."""
    if refusal := vendor_refusal(company.vendor):
        return Body(None, f"{company.name}: its {company.vendor} board isn't read: {refusal}", True)
    if cache and (cached := guard.board_answer(company.vendor, company.token)) is not None:
        if wanted is None or guard.open_for():
            return Body(cached)
        topped = _with_details(company, cached, get or paced(guard), known, wanted)
        if topped is not cached and known is None:
            guard.remember_board(company.vendor, company.token, topped)
        return Body(topped)
    if seconds := guard.open_for():
        return Body(None, f"{company.name}: its {company.vendor} board is paused for {seconds}s after repeated failures", True)
    didnt = f"{company.name}: its {company.vendor} board didn't answer"
    fetch = FETCHERS.get(company.vendor, _one_list)
    try:
        body = fetch(company, get or paced(guard), known=known, wanted=wanted)
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code == 429:
            guard.trip("HTTP 429")
        elif code >= 500:
            guard.failed(f"HTTP {code}")
        logfire.warn("{vendor} feed for {company} didn't answer", vendor=company.vendor, company=company.name)
        return Body(None, f"{didnt} (HTTP {code})")
    except httpx.HTTPError as exc:
        guard.failed(type(exc).__name__)
        logfire.warn("{vendor} feed for {company} didn't answer", vendor=company.vendor, company=company.name)
        return Body(None, f"{didnt} ({type(exc).__name__})")
    except Exception as exc:  # noqa: BLE001 — one board being down is not the run failing
        logfire.warn("{vendor} feed for {company} didn't answer", vendor=company.vendor, company=company.name)
        return Body(None, f"{didnt} ({type(exc).__name__})")
    if cache and known is None:
        guard.remember_board(company.vendor, company.token, body)
    return Body(body)


def parse(company: Company, body: Any) -> list[FeedJob]:
    """A board's raw answer as postings, by its vendor's parser."""
    return PARSERS[company.vendor](company, body)


def fetch_one(company: Company, *, redis: Any | None = None, wanted: Wanted | None = None) -> Fetched:
    """One company's open jobs, through the shared board cache, the host's pace and the vendor's breaker.

    `redis=None` means no shared state: the board is fetched as it always was. Callers that want the
    sharing pass the shared client (`shared_redis()`). `wanted` is `fetch_body`'s."""
    guard = Guard(redis, f"ats-{company.vendor}")
    body, error, paused = fetch_body(company, guard, wanted=wanted)
    if error:
        return Fetched([], error, paused)
    try:
        return Fetched(parse(company, body), complete=complete(body))
    except Exception:  # noqa: BLE001 — a shape WERA doesn't recognise is the same as no jobs
        logfire.warn("{vendor} feed for {company} had an unexpected shape", vendor=company.vendor, company=company.name)
        return Fetched([], f"{company.name}: its {company.vendor} board returned something WERA couldn't read")


def fetch_company(company: Company) -> tuple[list[FeedJob], str | None]:
    """One company's open jobs, or a short reason why not. Not shared: discovery confirms a board on its own."""
    got = fetch_one(company)
    return got.jobs, got.error


def fetch_all(
    companies: list[Company],
    *,
    on_read: Callable[[int, int, str], None] | None = None,
    redis: Any | None = None,
    wanted: Wanted | None = None,
) -> FeedResult:
    """Every watched company, one at a time. Public boards are small and this runs daily.
    `on_read(done, total, sentence)` is told each one as it answers, for the run's progress, and before
    a board that takes more than one request (`FETCHERS`, `DETAIL_VENDORS`) starts, so a bar doesn't sit
    on the last board read while a 700-posting one is paged through (14 Dec). An `on_read` that raises
    stops the fetch: that is how a cancelled run stops reading boards.

    A board another account already fetched today is read from the shared cache (A5), so two accounts
    watching one employer are one request, not two. `wanted` is `fetch_body`'s: details only for the
    postings the caller would keep."""
    redis = shared_redis() if redis is None else redis
    result = FeedResult()
    for number, company in enumerate(companies, 1):
        if on_read is not None and (company.vendor in FETCHERS or company.vendor in DETAIL_VENDORS):
            on_read(
                number - 1, len(companies), f"{company.name} · reading its {company.vendor} board ({number} of {len(companies)})"
            )
        got = fetch_one(company, redis=redis, wanted=wanted)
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
        if not got.complete:
            result.partial.add(key)
        result.jobs.extend(got.jobs)
    return result


def board_company(board: str) -> Company | None:
    """`"greenhouse:acme"` → a provisional `Company` good enough to fetch its feed.

    The same trick `ats_discovery.confirm` uses: a feed fetch only needs a vendor and a token,
    and the employer's real name is irrelevant to asking whether a job id is still listed.
    """
    vendor, _, token = board.partition(":")
    if not is_board(vendor, token):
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
        if not got.complete:
            result.partial.add(board)
        result.jobs.extend(got.jobs)
    return result


def closed_tokens(result: FeedResult, known: dict[str, Ats]) -> list[str]:
    """ATS-03: job ids that have gone from a feed that answered.

    `known` maps a job id to the ATS identity WERA stored for it. A company whose board failed
    this run is skipped entirely — absence of evidence isn't evidence the job closed. So is one whose
    list a page cap cut short (`partial`, 8 Dec): a job past the cap was simply not read.
    """
    seen = {f"{j.ats.vendor}:{j.ats.board_token}:{j.ats.job_id}" for j in result.jobs} | result.listed
    gone = []
    for job_id, ats in known.items():
        board = f"{ats.vendor}:{ats.board_token}"
        if board in result.answered and board not in result.partial and f"{board}:{ats.job_id}" not in seen:
            gone.append(job_id)
    return gone

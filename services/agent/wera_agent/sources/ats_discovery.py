"""Finding employers' boards from the titles you want (ATS-05).

The watchlist is WERA's best source — an employer publishing their own vacancies, no scraping,
no terms, and a real ATS identity that makes de-duplication exact. Its weakness was that
somebody had to know which companies to watch, and keep knowing: hand-maintaining thirty board
tokens is the kind of chore that silently stops happening, and a stale watchlist looks exactly
like a working one.

So the list is grown from the target titles instead. Firecrawl searches per title, restricted
to the vendors' public board domains, turn "AI Engineer" into a set of board tokens;
each one is confirmed by actually fetching the feed, and the survivors are written into the shared
`companies` table (`services.companies`). From then on they are polled free, daily, by `ats_feeds`.
One pass serves every account: its clock is a platform key, and what it finds is shared.

The split is deliberate, and it is what makes this cheap:

* **Discovery is paid and occasional.** Firecrawl credits, once a week by default.
* **Watching is free and daily.** Public JSON APIs, no key, no limit worth worrying about.

Searching the ATS domains on *every* run instead would cost 7 credits per job found and lose
ATS-03 — a job that vanishes from a feed can be marked closed, but a job that stops appearing
in search results has only stopped appearing in search results.

3 Dec: WERA reads nine vendors' feeds but this searched only the first three's domains, and read a
token only from the first path segment, so Recruitee, Personio, Workable, SmartRecruiters,
Teamtailor and BambooHR boards never reached the shared table. Each title now costs at most two
searches — one over the original three vendors' boards, one over the newer six — and a token is
read from the host or the path as each vendor puts it (`ats_tenants`). A board a saved job's apply
link names is turned into a candidate the same way (`boards_from_urls`), so a Teamtailor job found
by a Google search seeds its employer's board.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

import logfire

from ..config import Company
from ..domain.text import title_case
from ..http import host_of
from ..logging import redact
from .ats_tenants import HOST_TENANT_PARENTS, PATH_TENANT_HOSTS, RESERVED

# The domains each vendor's boards are searched on (Firecrawl `include_domains`, which it sends as
# `site:` operators, so a parent domain also covers its subdomains). A path-tenant vendor is searched
# on its exact board hosts; a host-tenant vendor on the parent its tenants sit under, since every
# employer has its own subdomain. Workable's legacy `acme.workable.com` hosts are still *read*
# (`HOST_TENANT_PARENTS`) but not searched: `workable.com` would mostly return Workable's own pages.
VENDOR_DOMAINS: dict[str, tuple[str, ...]] = {
    "greenhouse": PATH_TENANT_HOSTS["greenhouse"],
    "lever": PATH_TENANT_HOSTS["lever"],
    "ashby": PATH_TENANT_HOSTS["ashby"],
    "recruitee": HOST_TENANT_PARENTS["recruitee"],
    "personio": HOST_TENANT_PARENTS["personio"],
    "workable": PATH_TENANT_HOSTS["workable"],
    "smartrecruiters": PATH_TENANT_HOSTS["smartrecruiters"],
    "teamtailor": HOST_TENANT_PARENTS["teamtailor"],
    "bamboohr": HOST_TENANT_PARENTS["bamboohr"],
    # 8 Dec (M33): the documented newcomers.
    "pinpoint": HOST_TENANT_PARENTS["pinpoint"],
    "gem": PATH_TENANT_HOSTS["gem"],
    "polymer": PATH_TENANT_HOSTS["polymer"],
}

# One search per group per title. The original three stay a group of their own, so their results
# are exactly what they were before the newer six were added (a search returns `LIMIT_PER_QUERY`
# results however many domains it covers, and the old vendors' boards would crowd the new ones out).
# 8 Dec (M33): Pinpoint, Gem and Polymer join the second search rather than making a third, so a title
# still costs two searches and `discovery_max_queries` still covers as many titles.
VENDOR_GROUPS: tuple[tuple[str, ...], ...] = (
    ("greenhouse", "lever", "ashby"),
    ("recruitee", "personio", "workable", "smartrecruiters", "teamtailor", "bamboohr", "pinpoint", "gem", "polymer"),
)
SEARCH_GROUPS: list[list[str]] = [[d for v in group for d in VENDOR_DOMAINS[v]] for group in VENDOR_GROUPS]
SEARCH_DOMAINS = [d for domains in SEARCH_GROUPS for d in domains]

# Exact host → vendor, where the token is the first path segment:
#   job-boards.greenhouse.io/monzo/jobs/4471023     apply.workable.com/monzo/j/AB12CD/
#   jobs.lever.co/monzo/8f3c…                       jobs.smartrecruiters.com/Monzo/7444…
HOST_VENDOR = {host: vendor for vendor, hosts in PATH_TENANT_HOSTS.items() for host in hosts}
# Parent domain → vendor, where the token is the one label in front of it:
#   monzo.recruitee.com/o/…     monzo.jobs.personio.de/job/…     monzo.teamtailor.com/jobs/…
PARENT_VENDOR = {parent: vendor for vendor, parents in HOST_TENANT_PARENTS.items() for parent in parents}

_TOKEN = re.compile(r"^/([A-Za-z0-9][A-Za-z0-9._-]{1,62})(?:/|$)")
# A locale in front of the path's first part (`jobs.smartrecruiters.com/en-GB/acme/…`).
_LOCALE = re.compile(r"^/[a-z]{2}-[A-Za-z]{2}(?=/)")
# A host label: no dots, no underscores, and at least two characters, like a path token.
_LABEL = re.compile(r"^[a-z0-9][a-z0-9-]{0,61}[a-z0-9]$")

LIMIT_PER_QUERY = 10


@dataclass
class Candidate:
    vendor: str
    token: str
    matched: str  # the watch title whose search turned this up


@dataclass
class DiscoveryOutcome:
    found: list[Company] = field(default_factory=list)
    queries: int = 0
    credits_used: int = 0
    checked: int = 0  # candidate boards whose feed was fetched to confirm them
    rejected: int = 0  # candidates whose feed didn't answer, or had no jobs
    errors: list[str] = field(default_factory=list)


def board_from_url(url: str) -> tuple[str, str] | None:
    """`(vendor, token)` from a board or posting URL, or None when it isn't one.

    The token is read where the vendor puts it — the path on a path-tenant host, the one label in
    front of the parent on a host-tenant domain — in the form its feed takes (`ats_feeds.URLS`).
    A host two labels deep (`a.b.teamtailor.com`) is refused rather than guessed at. A locale in front
    of a path token is passed over (8 Dec).
    """
    host = host_of(url).removesuffix(".")
    path = _LOCALE.sub("", re.sub(r"^https?://[^/]+", "", url.split("?")[0].split("#")[0]) or "/")
    vendor = HOST_VENDOR.get(host)
    if vendor is not None:
        match = _TOKEN.match(path)
        if match is None:
            return None
        token = match.group(1)
        return None if token.lower() in RESERVED else (vendor, token)
    label, _, parent = host.partition(".")
    vendor = PARENT_VENDOR.get(parent)
    if vendor is None or not _LABEL.match(label) or label in RESERVED:
        return None
    return vendor, label


def boards_from_urls(urls: Iterable[str | None], matched: str = "") -> list[Candidate]:
    """The distinct boards a set of links names, demo boards left out, in the order first named.

    For saved jobs' apply links: a job found by a Google search or the hunt on a vendor's board
    names that employer's board even when it carries no `ats` identity of its own.
    """
    seen: set[tuple[str, str]] = set()
    out: list[Candidate] = []
    for url in urls:
        board = board_from_url(url or "")
        if board is None or board in seen or DEMO_TOKEN.search(board[1]):
            continue
        seen.add(board)
        out.append(Candidate(vendor=board[0], token=board[1], matched=matched))
    return out


def queries_for(titles: list[str], locations: list[str]) -> list[str]:
    """One query per title, with the locations as context rather than a hard filter.

    A title × location grid would multiply the credits for very little: a board's URL is the
    same whichever office the vacancy is in, and the location filtering happens later anyway,
    on the jobs themselves (`domain.filters`). Naming the locations in the query text still
    nudges the results towards the right country.
    """
    where = " ".join(f'"{loc}"' for loc in locations[:3] if loc.strip())
    return [f'"{title}" {where}'.strip() for title in titles if title.strip()]


def _client():  # noqa: ANN202 — the SDK's own type, imported lazily
    from firecrawl.v2 import FirecrawlClient

    from ..settings import get_settings

    env = get_settings()
    return FirecrawlClient(api_key=env.firecrawl_api_key.get_secret_value() if env.firecrawl_api_key else "")


def search_plan(titles: list[str], locations: list[str], max_queries: int) -> list[tuple[str, str, list[str]]]:
    """`(title, query, include_domains)` for each search a pass makes: one per vendor group per
    title, title by title, cut at `max_queries` searches in all.

    Title by title rather than group by group, so a short budget still searches the newer vendors
    for the first titles instead of spending it all on the original three.
    """
    plan = [
        (title, query, domains)
        for title, query in zip([t for t in titles if t.strip()], queries_for(titles, locations), strict=False)
        for domains in SEARCH_GROUPS
    ]
    return plan[: max(max_queries, 0)]


def search_boards(
    titles: list[str], locations: list[str], *, max_queries: int, credits_per_search: int
) -> tuple[list[Candidate], DiscoveryOutcome]:
    """Searches the ATS domains for each title and returns the board tokens found.

    At most two searches per title (`SEARCH_GROUPS`) and `max_queries` in all; each one is charged
    `credits_per_search`, failed or not, since Firecrawl charges for the attempt.
    """
    outcome = DiscoveryOutcome()
    plan = search_plan(titles, locations, max_queries)
    if not plan:
        return [], outcome

    from .firecrawl_search import platform_allows

    client = _client()
    seen: set[tuple[str, str]] = set()
    candidates: list[Candidate] = []

    for title, query, domains in plan:
        if not platform_allows(credits_per_search):
            outcome.errors.append("discovery stopped: the platform's Firecrawl day is used up")
            break
        try:
            result = client.search(query, sources=["web"], include_domains=domains, limit=LIMIT_PER_QUERY)
        except Exception as exc:  # noqa: BLE001 — one title failing is not the run failing
            detail = redact(" ".join(str(exc).split()))[:200] or type(exc).__name__
            logfire.warn("Board discovery for {title} failed: {error}", title=title, error=detail)
            outcome.errors.append(f"discover {title}: {detail}")
            outcome.queries += 1
            outcome.credits_used += credits_per_search
            continue

        outcome.queries += 1
        outcome.credits_used += credits_per_search
        for item in getattr(result, "web", None) or []:
            board = board_from_url(getattr(item, "url", None) or "")
            if board is None or board in seen or DEMO_TOKEN.search(board[1]):
                continue
            seen.add(board)
            candidates.append(Candidate(vendor=board[0], token=board[1], matched=title))

    logfire.info(
        "Board discovery found {count} candidate board(s) from {queries} query/queries",
        count=len(candidates),
        queries=outcome.queries,
    )
    return candidates, outcome


# An ATS vendor's own demo and test boards. They answer, carry hundreds of vacancies and are
# indexed by Google, so discovery confirmed one: "Leverdemo 8" put 312 sample jobs (data entry
# clerks, compensation associates) into a watchlist run on 14 Nov. 3 Dec: every vendor WERA reads,
# with or without a separator ("teamtailor-demo", "recruiteedemo2"), and a leading "demo-".
DEMO_TOKEN = re.compile(
    r"(^|[-_])(demo|sandbox|test|example|sample)([-_]?\d+)?$"
    r"|^(lever|greenhouse|ashby|recruitee|personio|workable|smartrecruiters|teamtailor|bamboohr"
    r"|pinpoint|gem|polymer)[-_]?(demo|sandbox|test)"
    r"|^(demo|sandbox)[-_]",
    re.I,
)


def confirm(candidate: Candidate, today: date) -> Company | None:
    """Fetches the board once to prove it exists, and to learn the employer's real name.

    A search result is evidence a URL existed when it was indexed, not that the board answers
    today. Confirming costs nothing — these are free public APIs — and it keeps dead tokens out
    of a file that is otherwise fetched every morning for ever.
    """
    from . import ats_feeds

    provisional = Company(name=title_case(candidate.token), vendor=candidate.vendor, token=candidate.token)  # type: ignore[arg-type]
    jobs, error = ats_feeds.fetch_company(provisional)
    if error or not jobs:
        return None
    # Greenhouse puts the employer's own name on every posting; the others don't, so the token
    # title-cased is the best available and the person can correct it in the file. Stripped
    # because a feed's own name routinely carries trailing whitespace, and it would be written
    # into a config file and quoted by the YAML dumper to preserve it.
    name = next(
        (j.company.strip() for j in jobs if j.company.strip() and j.company.strip() != provisional.name), provisional.name
    )
    return Company(
        name=name,
        vendor=candidate.vendor,  # type: ignore[arg-type]
        token=candidate.token,
        discovered_on=today,
        matched=candidate.matched,
    )


def discover(
    titles: list[str],
    locations: list[str],
    known: set[str],
    *,
    max_queries: int,
    credits_per_search: int,
    today: date,
) -> tuple[list[Company], DiscoveryOutcome]:
    """One discovery pass: search, then confirm the boards not already in service.

    `known` holds the boards in service (`"vendor:token"`). They are skipped rather than confirmed
    again, since the daily run fetches them anyway. What comes back is only what this pass
    confirmed. Writing it to the shared table is the caller's job (`services.companies.upsert_found`),
    which adds and refreshes and never deletes.
    """
    candidates, outcome = search_boards(titles, locations, max_queries=max_queries, credits_per_search=credits_per_search)

    from .ats_feeds import vendor_allowed

    confirmed: list[Company] = []
    for candidate in candidates:
        if f"{candidate.vendor}:{candidate.token}" in known:
            continue
        # 8 Dec (M33): a vendor `ats_vendors` hasn't switched on is never fetched, not even to confirm.
        if not vendor_allowed(candidate.vendor):
            continue
        outcome.checked += 1
        company = confirm(candidate, today)
        if company is None:
            outcome.rejected += 1
            continue
        confirmed.append(company)

    outcome.found = confirmed
    logfire.info(
        "Board discovery confirmed {confirmed} new board(s) ({rejected} rejected)",
        confirmed=len(confirmed),
        rejected=outcome.rejected,
    )
    return confirmed, outcome

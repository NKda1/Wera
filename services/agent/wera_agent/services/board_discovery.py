"""Discovery at scale (M36, 9 Dec): fill the corpus with every board WERA can find, for everyone.

Until now a board joined the shared table when one account's weekly search turned it up, or a saved
job's link named it, at most twenty a pass. The crawler (M32) reads every enabled board for everyone,
so each board found now feeds every account. Four ways in, all sharing `company_import`'s rules (a
candidate is confirmed by one fetch: it must answer, with open jobs; a board in service isn't fetched;
a board of a vendor `ats_vendors` holds back is recorded, never fetched):

* **Nightly adoption** (`adopt_nightly`, `wera discover saved`): the boards named by every account's
  open jobs *and* by the corpus's open feed postings — a Himalayas or Arbeitnow posting harvested
  (M35) often applies on the employer's own Greenhouse or Teamtailor board. Up to
  `discovery.saved.max_fetches` confirming fetches a night, the boards most links name first.
* **Tags from a board's own postings** (`retag`, `wera companies retag`): a board's role families
  and countries are what its open postings say, not only the title or profile it was found with,
  so `companies.adopt` hands it to the accounts whose work it actually advertises.
* **Gap-driven searches** (`discover_gaps`, `wera discover gaps`): what every account wants (target
  titles × countries, read only) against what the corpus holds (open postings per role family ×
  country). The biggest gaps get Serper `site:` searches over the vendors' board hosts, within
  `discovery.gaps.serper_share` of the Serper day and never its lookups' reserve.
* **Common Crawl** (`from_commoncrawl`, `wera discover commoncrawl`): the boards Common Crawl's URL
  index names (`sources.commoncrawl`), the unknown ones confirmed by one fetch paced as the crawler
  paces its own (`paced_fetch`). Manual only.

A board a pass fetched that didn't answer, or answered with no jobs, is recorded not in service
(`companies.record_tried`) and left alone for `discovery.retry_days`, so a bounded pass keeps moving
on to boards it hasn't tried instead of spending itself on the same dead links every night.
"""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from typing import Any

import logfire
from sqlalchemy import func, select

from ..clock import now_ms
from ..config import Company, wera
from ..db.models import CompanyRow, PostingRow, ProfileRow
from ..db.session import transaction
from ..domain.filters import title_tokens
from ..domain.places import country_name
from ..domain.role_family import OTHER, family_of
from ..errors import ApiError
from ..sources import ats_discovery, ats_feeds, commoncrawl
from . import companies as watchlist
from . import company_import

# The outcomes a pass records as tried (`companies.record_tried`): a fetch that answered nothing usable.
TRIED_STATES = ("didn't answer", "no jobs")
SOURCE_CORPUS = "corpus postings"
SOURCE_GAPS = "gap searches"
SOURCE_COMMONCRAWL = "Common Crawl"
# Retagged rows are written in transactions of this many, so a long pass never holds one open for long.
WRITE_CHUNK = 500


def _tried_keys(days: int | None = None) -> set[str]:
    with transaction() as session:
        return watchlist.recently_tried(session, days=wera().discovery.retry_days if days is None else days)


def remember_tried(outcomes: Iterable[company_import.Outcome], *, today: date) -> int:
    """Records the fetched boards that didn't confirm, so the next passes leave them alone for a while."""
    by_source: dict[str, list[tuple[Company, str]]] = defaultdict(list)
    for outcome in outcomes:
        if outcome.state in TRIED_STATES:
            by_source[outcome.candidate.origin].append((outcome.company, outcome.state))
    if not by_source:
        return 0
    added = 0
    with transaction() as session:
        for source, boards in by_source.items():
            added += watchlist.record_tried(session, boards, today=today, source=source)
    return added


# ---- nightly adoption --------------------------------------------------------------------------


def open_posting_links() -> list[dict[str, Any]]:
    """Read only: the corpus's open feed postings, as just the parts `company_import.boards_from_jobs`
    reads. Only `feed` postings: an `ats` posting was read from its own board, which is in the table.

    `data` is the normalised `Job` as `snapshot` stores it (snake case, `apply_url`); the camel-case
    keys are read too, for a harvest that stores the API's own shape."""
    data = PostingRow.data
    with transaction() as session:
        rows = session.execute(
            select(
                PostingRow.title,
                data["ats"],
                data["apply_url"].as_string(),
                data["applyUrl"].as_string(),
                data["url"].as_string(),
            ).where(PostingRow.closed_at.is_(None), PostingRow.source_kind != "ats")
        ).all()
    return [
        {"title": title, "ats": ats, "apply_url": snake, "applyUrl": camel, "url": url} for title, ats, snake, camel, url in rows
    ]


@dataclass
class Nightly:
    """One nightly adoption: what each source gave, and the pass's own report."""

    jobs: int
    postings: int
    report: company_import.Report
    tried_added: int = 0


def adopt_nightly(*, today: date, redis: Any | None = None, limit: int | None = None, dry_run: bool = False) -> Nightly:
    """`company_import.adopt_from_jobs` over every account's open jobs and every open feed posting in the
    corpus: bounded by `discovery.saved.max_fetches` (or `limit`), boards tried within `retry_days` left
    alone. Writes only the shared `companies` table."""
    cfg = wera().discovery
    jobs = company_import._open_jobs()
    postings = open_posting_links()
    report = company_import.adopt_from_jobs(
        [*jobs, *postings],
        today=today,
        redis=redis,
        limit=cfg.saved.max_fetches if limit is None else limit,
        skip=_tried_keys(),
        dry_run=dry_run,
        label=f"{company_import.SOURCE_SAVED} and {SOURCE_CORPUS}",
    )
    out = Nightly(jobs=len(jobs), postings=len(postings), report=report)
    if not dry_run:
        out.tried_added = remember_tried(report.outcomes, today=today)
    return out


# ---- tags from a board's own postings ----------------------------------------------------------


@dataclass
class Retag:
    boards: int = 0  # boards with open postings in the corpus
    changed: int = 0  # whose families or countries the pass changed
    postings: int = 0  # open postings read
    dry_run: bool = False


@lru_cache(maxsize=65536)
def _family(title: str) -> str:
    return family_of(title)


def board_tags(rows: Iterable[tuple[str, str, str, str | None]]) -> dict[tuple[str, str], tuple[list[str], list[str]]]:
    """`(vendor, token) → (role families, countries)` from `(vendor, token, title, country)` rows: the
    families as `companies._families` orders them, the countries most postings first."""
    families: dict[tuple[str, str], set[str]] = defaultdict(set)
    countries: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    for vendor, token, title, country in rows:
        key = (vendor, token)
        families[key].add(_family(title or ""))
        counted = countries[key]  # made even when this posting has no country: the board has an entry
        if country and country.strip():
            counted[country.strip().upper()] += 1
    return {
        key: (sorted(found - {OTHER}), sorted(countries[key], key=lambda c: (-countries[key][c], c)))
        for key, found in families.items()
    }


def retag(*, dry_run: bool = False) -> Retag:
    """Sets each board's `role_families` and `countries` from its open postings in the corpus. A board
    with none there (not crawled yet, or nothing open) keeps the tags it has. Only rows whose tags change
    are written."""
    out = Retag(dry_run=dry_run)

    def counted(rows: Iterable[Any]) -> Iterable[Any]:
        for row in rows:
            out.postings += 1
            yield row

    with transaction() as session:
        # Streamed: at 20k boards the open corpus is hundreds of thousands of rows, and only the tags are kept.
        tags = board_tags(
            counted(
                session.execute(
                    select(PostingRow.vendor, PostingRow.board_token, PostingRow.title, PostingRow.country)
                    .where(PostingRow.closed_at.is_(None), PostingRow.source_kind == "ats", PostingRow.board_token.is_not(None))
                    .execution_options(yield_per=5000)
                )
            )
        )
    with transaction() as session:
        current = {
            (r.vendor, r.token): (list(r.role_families or []), list(r.countries or []))
            for r in session.execute(select(CompanyRow.vendor, CompanyRow.token, CompanyRow.role_families, CompanyRow.countries))
        }
    changed = [key for key, value in tags.items() if key in current and current[key] != value]
    out.boards = sum(1 for key in tags if key in current)
    out.changed = len(changed)
    if dry_run:
        return out
    for start in range(0, len(changed), WRITE_CHUNK):
        with transaction() as session:
            for key in changed[start : start + WRITE_CHUNK]:
                row = session.get(CompanyRow, key)
                if row is not None:
                    row.role_families, row.countries = tags[key]
    logfire.info("Retagged {changed} of {boards} board(s) from their open postings", changed=out.changed, boards=out.boards)
    return out


# ---- gap-driven searches -----------------------------------------------------------------------


def cell_family(title: str) -> str:
    """A target title's demand cell: its role family, or — a title no family names (a nurse, a chef) —
    the words it is about, so "other" doesn't lump every such career into one cell."""
    found = _family(title)
    if found != OTHER:
        return found
    words = title_tokens(title)
    return f"{OTHER}:{' '.join(sorted(words))}" if words else OTHER


@dataclass
class Cell:
    """Demand for one (role family × country): the accounts asking, and the titles they ask with."""

    family: str
    country: str
    accounts: set[str] = field(default_factory=set)
    titles: Counter[str] = field(default_factory=Counter)


@dataclass
class Gap:
    family: str
    country: str
    need: int  # accounts wanting it
    have: int  # open postings the corpus holds for it
    deficit: int  # need × `postings_per_account` − have
    titles: list[str]  # most asked first


def demand() -> dict[tuple[str, str], Cell]:
    """Read only: every account's target titles × countries, from the search profiles. A profile with no
    countries asks for everywhere, which no `site:` search can aim at, so it adds no cell."""
    with transaction() as session:
        rows = session.execute(select(ProfileRow.user_id, ProfileRow.data).execution_options(all_accounts=True)).all()
    cells: dict[tuple[str, str], Cell] = {}
    for account, data in rows:
        data = data if isinstance(data, dict) else {}
        titles = [t.strip() for t in data.get("titles") or [] if isinstance(t, str) and t.strip()]
        countries = [c.strip().upper() for c in data.get("countries") or [] if isinstance(c, str) and c.strip()]
        for title in titles:
            family = cell_family(title)
            for country in countries:
                cell = cells.setdefault((family, country), Cell(family, country))
                cell.accounts.add(account)
                cell.titles[title] += 1
    return cells


def coverage(cells: dict[tuple[str, str], Cell]) -> Counter[tuple[str, str]]:
    """Open postings per demand cell, in the demanded countries only: a posting counts for its title's
    family, and a family-less posting for each family-less cell whose words its title has."""
    countries = sorted({country for _family, country in cells})
    have: Counter[tuple[str, str]] = Counter()
    if not countries:
        return have
    others: dict[str, list[tuple[str, set[str]]]] = defaultdict(list)
    for family, country in cells:
        if family.startswith(f"{OTHER}:"):
            others[country].append((family, set(family.split(":", 1)[1].split())))
    with transaction() as session:
        rows = session.execute(
            select(PostingRow.title, PostingRow.country, func.count())
            .where(PostingRow.closed_at.is_(None), PostingRow.country.in_(countries))
            .group_by(PostingRow.title, PostingRow.country)
        ).all()
    for title, country, n in rows:
        family = _family(title or "")
        if family != OTHER:
            have[(family, country)] += n
            continue
        if others.get(country):
            words = title_tokens(title or "")
            for cell, wanted in others[country]:
                if wanted <= words:
                    have[(cell, country)] += n
    return have


def gaps(postings_per_account: int | None = None) -> list[Gap]:
    """The demand cells the corpus covers worst, biggest deficit first: those with fewer open postings
    than `postings_per_account` for each account wanting them."""
    per = wera().discovery.gaps.postings_per_account if postings_per_account is None else postings_per_account
    cells = demand()
    have = coverage(cells)
    out: list[Gap] = []
    for key, cell in cells.items():
        deficit = len(cell.accounts) * per - have[key]
        if deficit <= 0:
            continue
        titles = sorted(cell.titles, key=lambda t: (-cell.titles[t], t))
        out.append(Gap(cell.family, cell.country, len(cell.accounts), have[key], deficit, titles))
    return sorted(out, key=lambda g: (-g.deficit, g.family, g.country))


def site_chunks(sites_per_query: int) -> list[list[str]]:
    """The vendors' board domains, by discovery's groups, in chunks a query can hold — only vendors WERA
    may read (`ats_vendors`), since a board found for a vendor switched off couldn't be confirmed."""
    size = max(sites_per_query, 1)
    out: list[list[str]] = []
    for group in ats_discovery.VENDOR_GROUPS:
        domains = [d for v in group if ats_feeds.vendor_allowed(v) for d in ats_discovery.VENDOR_DOMAINS[v]]
        out.extend(domains[i : i + size] for i in range(0, len(domains), size))
    return out


@dataclass(frozen=True)
class Planned:
    gap: Gap
    title: str
    q: str
    gl: str
    page: int


def plan(found: list[Gap], *, today: date, sites_per_query: int, pages: int, cap: int) -> list[Planned]:
    """Up to `cap` queries, biggest gap first, one per chunk of board domains. Each day asks a different
    one of a cell's titles and a different results page (of `pages`), so a daily re-ask finds new boards."""
    day = today.toordinal()
    chunks = site_chunks(sites_per_query)
    out: list[Planned] = []
    for gap in found:
        title = gap.titles[day % len(gap.titles)]
        for chunk in chunks:
            if len(out) >= cap:
                return out
            sites = " OR ".join(f"site:{d}" for d in chunk)
            where = f"({sites})" if len(chunk) > 1 else sites
            q = f'"{title}" {country_name(gap.country)} {where}'
            out.append(Planned(gap=gap, title=title, q=q, gl=gap.country.lower(), page=1 + day % max(pages, 1)))
    return out


@dataclass
class GapReport:
    gaps: list[Gap] = field(default_factory=list)
    planned: list[Planned] = field(default_factory=list)
    cap: int = 0
    asked: int = 0  # queries sent to the client (an answer Redis held is free, but still a slot)
    results: int = 0
    stopped: str | None = None
    report: company_import.Report | None = None  # the confirmation, when not a dry run
    tried_added: int = 0
    dry_run: bool = False
    errors: list[str] = field(default_factory=list)


def gap_cap(fraction: float | None = None) -> int:
    """The queries one gap pass may send: `serper_share` of the Serper day (`guard.daily.serper`)."""
    cfg = wera()
    share = cfg.discovery.gaps.serper_share if fraction is None else fraction
    return max(int((cfg.guard.daily.get("serper") or 0) * max(share, 0.0)), 0)


def _serper(redis: Any | None, cap: int) -> tuple[Any, Any]:
    """A Serper client for the pass, and its guard. A lookup client, so the day isn't split with the
    accounts searching (a platform pass would otherwise get one account's share); `discover_gaps`
    keeps it inside the searches' share itself (`Guard.spent`), so the lookups' reserve is never used."""
    from ..sources.provider_guard import Guard
    from ..sources.serper import Serper
    from ..tenancy import PLATFORM

    guard = Guard(redis, "serper", account=PLATFORM)
    return Serper(max_queries=cap, guard=guard, lookups=True), guard


def discover_gaps(
    *,
    today: date,
    dry_run: bool = False,
    redis: Any | None = None,
    client: Any | None = None,
    guard: Any | None = None,
    cap: int | None = None,
) -> GapReport:
    """One gap pass: the gaps, their `site:` queries within the cap, the boards the results name, each
    unknown one confirmed by a fetch and written as a discovery board with the title it was found for.
    A dry run computes and plans, and sends and writes nothing. `client`/`guard` are for tests (a fake
    Serper); by default the real one, through the provider guard, counted on the platform's meter."""
    from ..sources.provider_guard import scheduled_run

    cfg = wera().discovery.gaps
    out = GapReport(dry_run=dry_run, cap=gap_cap() if cap is None else cap)
    out.gaps = gaps()
    out.planned = plan(out.gaps, today=today, sites_per_query=cfg.sites_per_query, pages=cfg.pages, cap=out.cap)
    if dry_run or not out.planned:
        return out
    with scheduled_run():
        if client is None:
            try:
                client, guard = _serper(redis, out.cap)
            except ApiError as exc:  # no Serper key: nothing to ask, which is no failed pass
                out.stopped, out.errors = exc.code, [exc.message]
                return out
        found: list[company_import.Candidate] = []
        seen: set[tuple[str, str]] = set()
        for planned in out.planned:
            if out.asked >= out.cap:
                out.stopped = "cap"
                break
            if guard is not None and guard.spent():
                out.stopped = "the searches' share of the Serper day is used"
                break
            out.asked += 1
            results = client.search(planned.q, gl=planned.gl, hl="en", page=planned.page)
            if results is None:
                if getattr(client, "stopped", None):
                    out.stopped = client.stopped
                    break
                continue
            out.results += len(results)
            for result in results:
                board = ats_discovery.board_from_url(result.url)
                if board is None or not company_import._usable(*board):
                    continue
                if ats_discovery.DEMO_TOKEN.search(board[1]) or commoncrawl.folded(*board) in seen:
                    continue
                seen.add(commoncrawl.folded(*board))
                found.append(
                    company_import.Candidate(
                        vendor=board[0],
                        token=board[1],
                        name=None,
                        matched=planned.title,
                        discovered_on=today,
                        origin=watchlist.SOURCE_DISCOVERY,
                        sources=[SOURCE_GAPS],
                        from_url=True,
                    )
                )
        out.errors.extend(getattr(client, "errors", []) or [])
    out.report, out.tried_added = _confirm_and_write(
        found, today=today, redis=redis, limit=cfg.max_fetches, label=SOURCE_GAPS, skip_all_known=False
    )
    logfire.info(
        "Gap discovery: {asked} search(es) over {gaps} gap(s), {written} board(s) written",
        asked=out.asked,
        gaps=len({(p.gap.family, p.gap.country) for p in out.planned}),
        written=out.report.written,
    )
    return out


# ---- confirming and writing what a pass found --------------------------------------------------


def known_boards(*, all_rows: bool) -> set[tuple[str, str]]:
    """Folded `(vendor, token)` of the boards to leave out: every row in the table (`all_rows`, Common
    Crawl's rule: the index is no fresh evidence), else those in service or tried recently."""
    with transaction() as session:
        if all_rows:
            rows = session.execute(select(CompanyRow.vendor, CompanyRow.token)).all()
            return {commoncrawl.folded(v, t) for v, t in rows}
        keys = watchlist.enabled_boards(session) | watchlist.recently_tried(session, days=wera().discovery.retry_days)
    out: set[tuple[str, str]] = set()
    for key in keys:
        vendor, _, token = key.partition(":")
        out.add(commoncrawl.folded(vendor, token))
    return out


def _confirm_and_write(
    candidates: list[company_import.Candidate],
    *,
    today: date,
    redis: Any | None,
    limit: int,
    label: str,
    skip_all_known: bool,
    dry_run: bool = False,
    fetch: Callable[[Company], ats_feeds.Fetched] | None = None,
) -> tuple[company_import.Report, int]:
    """The unknown candidates, at most `limit` fetched, confirmed and written by `company_import`'s own
    steps; those that didn't confirm recorded as tried. Returns (the report, tried rows added)."""
    known = known_boards(all_rows=skip_all_known)
    fresh = [c for c in candidates if commoncrawl.folded(c.vendor, c.token) not in known]
    count = company_import.SourceCount(label, entries=len(candidates), boards=len(fresh))
    report = company_import.Report(sources=[count], distinct=len(candidates), dry_run=dry_run)
    report.tried_recently = len(candidates) - len(fresh)
    report.candidates, report.held_back = company_import.hold_back(fresh, in_service=set(), limit=limit, links_only=False)
    if dry_run or not report.candidates:
        return report, 0
    report.outcomes = company_import.confirm_all(report.candidates, in_service=set(), redis=redis, fetch=fetch)
    with transaction() as session:
        report.written = company_import.write(session, report.outcomes, today=today)
    return report, remember_tried(report.outcomes, today=today)


def paced_fetch(redis: Any | None) -> Callable[[Company], ats_feeds.Fetched]:
    """One board read as the crawler reads it (`crawler.net`): a turn from the host's and vendor's bucket
    first (in this process without Redis), no "send anyway", the crawler's User-Agent, and the vendor's
    breaker. For a pass that may confirm hundreds of boards on one host in a row. A board the rate limiter
    gave no turn is `paused`, not a board that didn't answer."""
    from ..crawler.net import Net, Seen
    from ..crawler.ratelimit import RateLimiter
    from ..sources.provider_guard import Guard

    net = Net(RateLimiter(redis))

    def fetch(company: Company) -> ats_feeds.Fetched:
        seen = Seen()
        got = ats_feeds.fetch_body(
            company, Guard(redis, f"ats-{company.vendor}"), get=net.getter(company.vendor, seen), cache=False
        )
        if got.error:
            return ats_feeds.Fetched([], got.error, got.paused or seen.throttled)
        try:
            return ats_feeds.Fetched(ats_feeds.parse(company, got.body), complete=ats_feeds.complete(got.body))
        except Exception:  # noqa: BLE001 — a shape WERA doesn't recognise is the same as no jobs (`fetch_one`)
            return ats_feeds.Fetched([], f"{company.name}: its {company.vendor} board returned something WERA couldn't read")

    return fetch


# ---- Common Crawl ------------------------------------------------------------------------------


@dataclass
class CommonCrawlReport:
    scan: commoncrawl.Scan
    report: company_import.Report
    tried_added: int = 0


def from_commoncrawl(
    *,
    today: date,
    vendors: list[str] | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    start_page: int = 0,
    index: commoncrawl.Index | None = None,
    redis: Any | None = None,
    fetch: Callable[[Company], ats_feeds.Fetched] | None = None,
) -> CommonCrawlReport:
    """`wera discover commoncrawl`: the boards the index names, every board the table already holds left
    out, at most `limit` (`discovery.commoncrawl.max_confirm`) confirmed by one paced fetch each and
    written as discovery boards. A dry run reads the index and writes nothing, fetching no board."""
    cfg = wera().discovery.commoncrawl
    scanned = commoncrawl.scan(vendors, index=index, start_page=start_page)
    candidates = [
        company_import.Candidate(
            vendor=vendor,
            token=token,
            name=None,
            matched=None,
            discovered_on=today,
            origin=watchlist.SOURCE_DISCOVERY,
            sources=[SOURCE_COMMONCRAWL],
            from_url=True,
        )
        for vendor, token in scanned.boards
    ]
    report, tried = _confirm_and_write(
        candidates,
        today=today,
        redis=redis,
        limit=cfg.max_confirm if limit is None else limit,
        label=SOURCE_COMMONCRAWL,
        skip_all_known=True,
        dry_run=dry_run,
        fetch=fetch or (None if dry_run else paced_fetch(redis)),
    )
    report.demo_left_out = scanned.demo_left_out
    return CommonCrawlReport(scan=scanned, report=report, tried_added=tried)


# ---- the scheduled jobs ------------------------------------------------------------------------


def scheduled(kind: str) -> None:
    """One scheduled pass (`api.scheduler`): "adopt", "retag" or "gaps". Each logs what it did; a pass
    switched off since the schedule was built does nothing."""
    cfg = wera().discovery
    today = watchlist.today_of(now_ms())
    redis = ats_feeds.shared_redis()
    if kind == "adopt" and cfg.saved.enabled:
        done = adopt_nightly(today=today, redis=redis)
        logfire.info(
            "Nightly adoption: {written} board(s) written from {jobs} job(s) and {postings} posting(s)",
            written=done.report.written,
            jobs=done.jobs,
            postings=done.postings,
        )
    elif kind == "retag" and cfg.retag.enabled:
        retag()
    elif kind == "gaps" and cfg.gaps.enabled:
        discover_gaps(today=today, redis=redis)

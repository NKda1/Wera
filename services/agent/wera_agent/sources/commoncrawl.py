"""Common Crawl's URL index, read for employer boards (M36, 9 Dec).

Discovery finds a board when a search, a saved job or a harvested posting names it. Common Crawl
has already seen most of them: every month it crawls billions of pages and publishes an index of
the URLs it fetched, which anyone may ask by URL pattern (a CDX server, `index.commoncrawl.org`).
Asked for `boards.greenhouse.io/*` or `*.teamtailor.com`, it lists the pages it holds there, and
each page names its employer's board (`ats_discovery.board_from_url`). Free, keyless, and no search
credits — but slow, and run on donated capacity, so this module is a careful guest:

* **One request at a time**, at least `discovery.commoncrawl.delay_seconds` apart, however the
  caller loops. Never in parallel.
* **A User-Agent naming who to contact** (`crawler.contact`), as the crawler's.
* **A 503 or 429 is "slow down"**: waited out (its `Retry-After`, else a doubling backoff from
  `retry_seconds`) and asked again, up to `retries` times, then left for another run.
* **Bounded**: at most `max_pages` CDX pages per pattern a run, from `start_page` on, so a run reads
  a slice of a vendor and the next run (`--page`) can carry on from where it stopped.

This module only reads the index and turns URLs into distinct boards (`scan`). Skipping the boards
WERA knows, confirming the rest with one paced fetch each and writing them is
`services.board_discovery.from_commoncrawl`. Manual only (`wera discover commoncrawl`): nothing
schedules it.
"""

import json
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import httpx
import logfire

from ..config import DiscoveryCommonCrawl, wera
from ..http import request
from ..logging import redact
from . import ats_feeds
from .ats_discovery import DEMO_TOKEN, VENDOR_DOMAINS, board_from_url
from .ats_tenants import HOST_TENANT_PARENTS, PATH_TENANT_HOSTS

INDEX = "https://index.commoncrawl.org"
COLLINFO = f"{INDEX}/collinfo.json"
# The vendors searched by default: those discovery searches (`ats_discovery.VENDOR_DOMAINS`, the
# documented APIs). An undocumented vendor's patterns are read only when asked for by name (`--vendor`),
# and its boards are then recorded and held (`companies.record_held`), never fetched, until it is switched on.
DEFAULT_VENDORS = tuple(VENDOR_DOMAINS)
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
BACKOFF_MAX_SECONDS = 300.0


def patterns_for(vendor: str) -> list[str]:
    """The CDX URL patterns a vendor's boards sit under: `host/*` where the tenant is the path's first
    part (`jobs.lever.co/*`), `*.parent` where it is the host's first label (`*.teamtailor.com`).

    A searched vendor uses discovery's own domains (so `*.workable.com`, mostly Workable's marketing
    pages, isn't read); another uses every host `ats_tenants` reads for it."""
    path_hosts = set(PATH_TENANT_HOSTS.get(vendor, ()))
    if vendor in VENDOR_DOMAINS:
        domains: tuple[str, ...] = VENDOR_DOMAINS[vendor]
    else:
        domains = PATH_TENANT_HOSTS.get(vendor, ()) + HOST_TENANT_PARENTS.get(vendor, ())
    return [f"{d}/*" if d in path_hosts else f"*.{d}" for d in domains]


def known_vendors() -> list[str]:
    """Every vendor a pattern can be built for: a `--vendor` outside these is refused."""
    return sorted(v for v in ats_feeds.URLS if patterns_for(v))


@dataclass
class Index:
    """The CDX server, asked politely: one request at a time, `delay_seconds` apart, 503s waited out."""

    config: DiscoveryCommonCrawl = field(default_factory=lambda: wera().discovery.commoncrawl)
    contact: str = field(default_factory=lambda: wera().crawler.contact)
    sleep: Callable[[float], Any] = time.sleep
    clock: Callable[[], float] = time.monotonic
    requests: int = 0
    errors: list[str] = field(default_factory=list)
    _last: float | None = field(default=None, repr=False)

    def _turn(self) -> None:
        """Waits until `delay_seconds` have passed since the last request ended."""
        if self._last is None:
            return
        wait = self.config.delay_seconds - (self.clock() - self._last)
        if wait > 0:
            self.sleep(wait)

    def _backoff(self, attempt: int, response: httpx.Response | None = None) -> float:
        if response is not None:
            try:
                return min(max(float(response.headers.get("retry-after") or ""), 0.0), BACKOFF_MAX_SECONDS)
            except ValueError:
                pass
        return min(self.config.retry_seconds * 2**attempt, BACKOFF_MAX_SECONDS)

    def get(self, url: str, params: dict[str, Any] | None = None) -> httpx.Response | None:
        """One answer, or None after the retries (the reason in `errors`). A 404 is an answer: the CDX
        server's "no captures"."""
        tries = max(self.config.retries, 0) + 1
        for attempt in range(tries):
            self._turn()
            try:
                response = request(
                    "GET", url, params=params, headers={"user-agent": self.contact}, timeout=self.config.timeout_seconds
                )
            except httpx.TransportError as exc:
                self._last, self.requests = self.clock(), self.requests + 1
                if attempt + 1 >= tries:
                    self.errors.append(f"{url}: {type(exc).__name__}")
                    return None
                self.sleep(self._backoff(attempt))
                continue
            self._last, self.requests = self.clock(), self.requests + 1
            if response.status_code in RETRY_STATUSES:
                if attempt + 1 >= tries:
                    self.errors.append(f"{url}: HTTP {response.status_code} after {tries} tries")
                    return None
                logfire.info("Common Crawl asked us to slow down (HTTP {status})", status=response.status_code)
                self.sleep(self._backoff(attempt, response))
                continue
            return response
        return None  # pragma: no cover — the last attempt returns

    def latest(self) -> tuple[str, str] | None:
        """The newest collection, `(id, its CDX API URL)`: `collinfo.json` lists them newest first."""
        response = self.get(COLLINFO)
        if response is None or response.status_code != 200:
            if response is not None:
                self.errors.append(f"{COLLINFO}: HTTP {response.status_code}")
            return None
        try:
            first = response.json()[0]
            ident = str(first["id"])
        except (ValueError, LookupError, TypeError):
            self.errors.append(f"{COLLINFO}: not the list of collections it should be")
            return None
        return ident, str(first.get("cdx-api") or f"{INDEX}/{ident}-index")

    def page_count(self, api: str, pattern: str) -> int:
        """How many CDX pages a pattern's captures take (`showNumPages`); 0 when it has none."""
        response = self.get(api, {"url": pattern, "output": "json", "showNumPages": "true"})
        if response is None or response.status_code == 404:
            return 0
        if response.status_code != 200:
            self.errors.append(f"{pattern}: HTTP {response.status_code}")
            return 0
        try:
            return max(int(response.json()["pages"]), 0)
        except (ValueError, LookupError, TypeError):
            self.errors.append(f"{pattern}: the page count wasn't a number")
            return 0

    def urls(self, api: str, pattern: str, page: int) -> list[str] | None:
        """One page's captured URLs (`fl=url`, one JSON object a line), or None when it couldn't be read."""
        response = self.get(api, {"url": pattern, "output": "json", "fl": "url", "page": str(page)})
        if response is None:
            return None
        if response.status_code == 404:
            return []
        if response.status_code != 200:
            self.errors.append(f"{pattern} page {page}: HTTP {response.status_code}: {redact(response.text[:120])}")
            return None
        out: list[str] = []
        for line in response.text.splitlines():
            try:
                found = json.loads(line).get("url")
            except (ValueError, AttributeError):
                continue
            if isinstance(found, str) and found:
                out.append(found)
        return out


@dataclass
class Scanned:
    """One pattern's read: its pages in all, the pages read, the URLs they listed and the new boards."""

    vendor: str
    pattern: str
    pages: int = 0
    read: list[int] = field(default_factory=list)
    urls: int = 0
    boards: int = 0


@dataclass
class Scan:
    collection: str | None = None
    patterns: list[Scanned] = field(default_factory=list)
    boards: list[tuple[str, str]] = field(default_factory=list)  # (vendor, token), first spelling seen
    demo_left_out: int = 0
    errors: list[str] = field(default_factory=list)
    requests: int = 0


def folded(vendor: str, token: str) -> tuple[str, str]:
    """A board's identity for "have we seen it": a path token's case is the link's, not the board's
    (`boards.greenhouse.io/Acme` and `/acme` are one board), so it is compared without it."""
    return vendor, token.casefold()


def scan(
    vendors: Iterable[str] | None = None,
    *,
    index: Index | None = None,
    max_pages: int | None = None,
    start_page: int = 0,
) -> Scan:
    """The distinct boards the newest collection's captures name, for each vendor's patterns, reading
    pages `start_page` to `start_page + max_pages - 1` of each. Demo boards and URLs that name no board
    are left out; nothing is fetched from the vendors here."""
    index = index or Index()
    pages_each = index.config.max_pages if max_pages is None else max_pages
    out = Scan()
    latest = index.latest()
    if latest is None:
        out.errors, out.requests = list(index.errors), index.requests
        return out
    out.collection, api = latest
    seen: set[tuple[str, str]] = set()
    for vendor in vendors or DEFAULT_VENDORS:
        for pattern in patterns_for(vendor):
            scanned = Scanned(vendor=vendor, pattern=pattern)
            out.patterns.append(scanned)
            scanned.pages = index.page_count(api, pattern)
            for page in range(max(start_page, 0), min(scanned.pages, max(start_page, 0) + max(pages_each, 0))):
                urls = index.urls(api, pattern, page)
                if urls is None:
                    break  # the index is struggling: the rest of this pattern waits for another run
                scanned.read.append(page)
                scanned.urls += len(urls)
                for url in urls:
                    board = board_from_url(url)
                    if board is None or not ats_feeds.is_board(*board):
                        continue
                    if (key := folded(*board)) in seen:
                        continue
                    seen.add(key)
                    if DEMO_TOKEN.search(board[1]):
                        out.demo_left_out += 1
                        continue
                    out.boards.append(board)
                    scanned.boards += 1
    out.errors, out.requests = list(index.errors), index.requests
    logfire.info(
        "Common Crawl {collection}: {boards} board(s) named in {requests} request(s)",
        collection=out.collection,
        boards=len(out.boards),
        requests=out.requests,
    )
    return out

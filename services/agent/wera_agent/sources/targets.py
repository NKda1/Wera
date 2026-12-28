"""Where discovered postings wait for the Harvester (SRCH-20, between stages 2 and 3).

The Strategist finds more postings than one search should read — the 8–12 rule (SRCH-26) stops
reading at twelve — so the rest wait here, and "Find more" serves them without paying to search
again. Redis rather than SQLite because none of it is a record: a queue lasts a day, and a
posting the Harvester turned down is remembered for a week so discovery doesn't queue it again.

The kinds of key, all under `wera:`:

* `wera:pool:<pool>` — the queue: postings in a sorted set, scored by how well each matches the
  CV (17 Nov). The pool key is the CV version and what the person looks for — titles, level —
  but not *where*: a posting found for Zürich waits in the pool when Zürich is unticked, and is
  read again if it comes back, and with several places the best match is read first wherever it
  is (`take(accept=…)`). A new CV starts an empty pool (`retire_others`).
* `wera:queued:<pool>` — the same postings as a set of URL hashes, so a second discovery pass
  doesn't queue a posting twice.
* `wera:tiers:<plan>`, `wera:postings:<plan>` — which tiers of *this* plan were sent and what they
  found; the plan key includes where, since a new place is new searches.
* `wera:seen:<hash>` — a posting the Harvester rejected, and why, for seven days.

Demo mode never connects (DEMO-02), and an unreachable Redis stops a search before anything is
spent rather than partway through it.
"""

import hashlib
import json
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

import logfire

from ..config import wera
from ..domain.dedupe import canonical_url
from ..errors import ApiError
from ..settings import get_settings

PREFIX = "wera:"
QUEUE_TTL_SECONDS = 24 * 60 * 60
SEEN_TTL_SECONDS = 7 * 24 * 60 * 60


@dataclass(frozen=True)
class Target:
    """One posting, as discovery found it. Everything the Harvester needs, and nothing it reads."""

    url: str
    host: str
    # "open" — a Google search; "board" — a `site:` search of a board in sites.yaml; "feed" — a
    # full-text job API (SRCH-31), read from the API rather than its page.
    source: str
    query: str
    rank: int  # 0 is best: tier, then query, then the result's position
    title: str
    snippet: str
    date: str | None
    # The job API it came from ("reed", "adzuna"), also for a snippet API's lead whose original
    # posting was found (SRCH-32). Shown on the job as "via Reed". Defaulted, so postings queued
    # before these fields existed still load.
    via: str | None = None
    # What a feed's own reader needs: Reed's job id, USAJOBS' whole posting.
    payload: dict[str, Any] | None = None
    # The country it was searched for (a query's `gl`, lower case), so a pool kept across a change
    # of where can serve only the places now ticked. None when a search had no country.
    country: str | None = None
    # The page of jobs a hunted link was found on (SRCH-22, 21 Nov), None for anything else. What a
    # search doesn't read of these becomes a preview at its end, named for that page's site.
    listing: str | None = None


# How a pool scores postings: (title, snippet) pairs to scores, higher better. `prefilter.lead_ranker`.
type Ranker = Callable[[list[tuple[str, str]]], list[float]]


def plan_key(cv_version: int, profile_key: str) -> str:
    return f"{cv_version}-{profile_key}"


def url_key(url: str) -> str:
    return hashlib.sha256((canonical_url(url) or url).encode()).hexdigest()[:24]


# 31 Nov: one client for the process, made once and reused (Upstash bills per command, and a client per call
# opened a connection per call). It is pinged when made and again once it is older than `PING_EVERY_SECONDS`,
# so a Redis that has gone away is still reported as REDIS_DOWN, without a ping on every call.
PING_EVERY_SECONDS = 60.0
# 21 Dec: the check is a write. Upstash past its monthly request limit still answers reads (PING, GET)
# and refuses every write, so a ping passed and the search failed later with no reason given.
HEALTH_KEY = f"{PREFIX}health"
HEALTH_TTL_SECONDS = 120
REDIS_FULL_MESSAGE = (
    "Search is unavailable: the Redis request limit is reached. Jobs from the shared job database still"
    " arrive; live searches resume when the limit resets or the plan is raised."
)
_client: Any = None
_client_url: str | None = None
_client_checked_at: float = 0.0
_client_lock = threading.Lock()


def connect() -> Any:
    """A Redis client, checked with a write at most once a minute. Raises `REDIS_DOWN` before anything is
    spent if it won't answer, and `REDIS_FULL` if it answers but takes no writes (a request limit)."""
    global _client, _client_url, _client_checked_at
    if get_settings().wera_demo_mode:
        raise ApiError(409, "DEMO_MODE", "Demo mode makes no outbound requests, Redis included.")
    import redis

    url = get_settings().redis_url
    with _client_lock:
        if _client is None or _client_url != url:
            _client = redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=2, socket_timeout=5)
            _client_url, _client_checked_at = url, 0.0
        if time.monotonic() - _client_checked_at < PING_EVERY_SECONDS:
            return _client
        try:
            _client.set(HEALTH_KEY, "1", ex=HEALTH_TTL_SECONDS)
        except redis.ResponseError as refused:
            _client, _client_checked_at = None, 0.0
            if "max requests limit" in str(refused).lower():
                raise ApiError(503, "REDIS_FULL", REDIS_FULL_MESSAGE) from None
            raise ApiError(503, "REDIS_DOWN", f"Redis refused the search ({refused}).") from None
        except redis.RedisError:
            _client, _client_checked_at = None, 0.0  # a broken client is made again on the next call
            raise ApiError(503, "REDIS_DOWN", "Start Redis to search: `brew services start redis` (or set REDIS_URL).") from None
        _client_checked_at = time.monotonic()
        return _client


def source_of(target: Target) -> str:
    """Which source found a posting, for each source's floor of a search's reads (SRCH-26): the job
    API that found it, by id ("reed", "himalayas") — a snippet API's lead whose original was found
    too — else "google": the open web, a board's `site:` search, a hunted link and Firecrawl's
    stand-in search are one source (23 Nov), the search engine."""
    return target.via or "google"


def source_floor(n: int, active: int, share: float | None = None) -> int:
    """Each source's floor of `n` reads (SRCH-26, 23 Nov): `share` (`source_share.floor_share`,
    about half) of them shared out evenly between the `active` sources with leads, at least one
    each. None with no source, or with `share` 0 (the floors off)."""
    share = wera().source_share.floor_share if share is None else share
    if active <= 0 or share <= 0:
        return 0
    return max(1, int(n * share) // active)


def _under_floor(left: "list[Any]", source: "Callable[[Any], str]", got: dict[str, int], floor: int) -> list[str]:
    """The sources with something in `left` still under `floor`, the one with fewest reads first
    (then the one whose best is best)."""
    if floor <= 0:
        return []
    present = dict.fromkeys(source(x) for x in left)
    return sorted((s for s in present if got.get(s, 0) < floor), key=lambda s: got.get(s, 0))


def country_floor(n: int, countries: "list[str] | tuple[str, ...]") -> int:
    """Each ticked country's floor of `n` reads or lookups (SRCH-26): `n ÷ countries`, none with
    one country. `Balance` and `floors_first` share it, so a search's lookups are shared out by
    the same rule as its reads."""
    return n // len(countries) if len(countries) > 1 else 0


def floors_first(
    ordered: "list[Any]",
    n: int,
    countries: "list[str] | tuple[str, ...]",
    country: "Callable[[Any], str | None]",
    *,
    floor_ok: "Callable[[Any], bool] | None" = None,
    limit: int | None = None,
    source: "Callable[[Any], str] | None" = None,
) -> list[int]:
    """Which of `ordered` (best match first) take `n` slots — a search's lookups, or the previews a
    short search reads (SRCH-32, 22 Nov) — by `Balance.choose`'s rule: a ticked country under its
    floor (`country_floor` of `n`) goes first with its best, the one with fewest first, from those
    `floor_ok` allows (the ones at the lookup bar or above); then the rest best match first,
    whichever country. A country with none left gives the rest of its share back. Returns the
    positions in the order they were taken, `limit` of them (default `n`).

    With `source` (23 Nov), each source's floor too (`source_floor` of `n`, between the sources in
    `ordered`): within the country whose turn it is — or anywhere, once every country has its
    floor — a source under its floor goes first with its best that `floor_ok` allows, the one with
    fewest first. No ceilings: past the floors, the best match, whichever source.

    The allowance went best match first until 22 Nov, so with Great Britain, Switzerland and the
    Netherlands ticked the British leads took it all: 28 Swiss previews waited, one Swiss job read."""
    take = n if limit is None else limit
    if take <= 0 or not ordered:
        return []
    ticked = list(dict.fromkeys(c.lower() for c in countries))
    floor = country_floor(n, ticked)
    got = dict.fromkeys(ticked, 0)
    dry: set[str] = set()
    left = list(range(len(ordered)))
    chosen: list[int] = []
    place = [(country(x) or "").lower() for x in ordered]
    ok = [floor_ok is None or floor_ok(x) for x in ordered]
    kind = [source(x) for x in ordered] if source is not None else None
    per_source = source_floor(n, len(set(kind))) if kind is not None else 0
    by_source: dict[str, int] = {}
    while len(chosen) < take and left:
        pick = None
        behind = [c for c in ticked if got[c] < floor and c not in dry]
        pool = left
        for c in sorted(behind, key=lambda c: got[c]):
            mine = [i for i in left if place[i] == c and ok[i]]
            if mine:
                pool = mine
                pick = mine[0]
                break
            dry.add(c)
        if kind is not None:
            # Within the country whose turn it is (or anywhere), a source under its floor first.
            eligible = [i for i in pool if ok[i]]
            under = _under_floor(eligible, lambda i: kind[i], by_source, per_source)
            if under:
                pick = next(i for i in eligible if kind[i] == under[0])
        if pick is None:
            pick = left[0]
        left.remove(pick)
        chosen.append(pick)
        if place[pick] in got:
            got[place[pick]] += 1
        if kind is not None:
            by_source[kind[pick]] = by_source.get(kind[pick], 0) + 1
    return chosen


@dataclass
class Balance:
    """A search's reads so far, and the floors under them (SRCH-26). No ceilings.

    1. **Each ticked country's floor** (about `per_run ÷ countries` of the reads), so a place with
       weaker matches still gets its share.
    2. **Each source's floor** (23 Nov): about half the reads (`source_share.floor_share`) shared
       out evenly between the sources with leads in the pool — Google (the open web, boards, hunted
       links and Firecrawl) and each job API by id (`source_of`) — at least one each. Within the
       country whose turn it is, or anywhere once every country has its floor, a source under its
       floor goes first with its best posting, the one with fewest reads first.
    3. **The rest go to the best match**, from anywhere: one site can hold a lot of good jobs.

    A floor gives way rather than leave a slot empty: a country or a source with nothing left gives
    its share up. On 23 Nov (run-224, US/CA) all 26 postings read were Himalayas', with 318 Adzuna,
    Jooble and Careerjet leads waiting; the per-source ceiling of 18 Nov (40%) went on 20 Nov, and
    stays gone — a floor guarantees a share without capping the best.
    """

    countries: list[str]
    per_run: int
    by_country: dict[str, int] = field(default_factory=dict)
    by_source: dict[str, int] = field(default_factory=dict)
    # Ticked countries that were under their floor with nothing of theirs left to read (19 Nov).
    dry: set[str] = field(default_factory=set)
    # 23 Nov: the sources with leads in the pool so far, and those under their floor that ran dry.
    sources: set[str] = field(default_factory=set)
    dry_sources: set[str] = field(default_factory=set)
    # 23 Nov: of `by_source`, the leads scored on their summary to make up a snippet source's floor.
    on_summary: dict[str, int] = field(default_factory=dict)
    floor_share: float = field(default_factory=lambda: wera().source_share.floor_share)

    @property
    def floor(self) -> int:
        return country_floor(self.per_run, self.countries)

    @property
    def source_floor(self) -> int:
        """Each source's floor: `floor_share` of `per_run`, shared between the sources seen with
        leads. A source that appears later (a Google tier after the APIs) joins the share."""
        return source_floor(self.per_run, len(self.sources), self.floor_share)

    def note(self, target: Target) -> None:
        if target.country:
            self.by_country[target.country] = self.by_country.get(target.country, 0) + 1
        source = source_of(target)
        self.by_source[source] = self.by_source.get(source, 0) + 1

    def note_summary(self, source: str, country: str | None) -> None:
        """One snippet lead scored on its summary towards `source`'s floor (23 Nov): a read, counted
        as one, and said as one in the split ("adzuna 2 (1 on its summary)")."""
        self.sources.add(source)
        if country:
            self.by_country[country] = self.by_country.get(country, 0) + 1
        self.by_source[source] = self.by_source.get(source, 0) + 1
        self.on_summary[source] = self.on_summary.get(source, 0) + 1

    def under_floor(self) -> dict[str, int]:
        """The sources still under their floor, and how many reads each is short of it."""
        floor = self.source_floor
        return {s: floor - self.by_source.get(s, 0) for s in sorted(self.sources) if self.by_source.get(s, 0) < floor}

    def choose(self, ordered: list[Target], n: int) -> list[Target]:
        """Up to `n` of `ordered` (best match first): each ticked country's floor first, each
        source's floor within it, then the best match."""
        chosen: list[Target] = []
        left = list(ordered)
        self.sources |= {source_of(t) for t in ordered}
        while len(chosen) < n and left:
            pick = None
            pool = left
            # A ticked country under its floor goes first: its best posting, if it has one.
            behind = [c for c in self.countries if self.by_country.get(c, 0) < self.floor]
            for country in sorted(behind, key=lambda c: self.by_country.get(c, 0)):
                mine = [t for t in left if t.country == country]
                if mine:
                    pool = mine
                    pick = mine[0]
                    break
                self.dry.add(country)
            # A source under its floor next — within that country's turn, or anywhere.
            floor = self.source_floor
            present = {source_of(t) for t in left}
            self.dry_sources |= {s for s in self.sources - present if self.by_source.get(s, 0) < floor}
            under = _under_floor(pool, source_of, self.by_source, floor)
            if under:
                pick = next(t for t in pool if source_of(t) == under[0])
            if pick is None:
                pick = left[0]
            left.remove(pick)
            chosen.append(pick)
            self.note(pick)
        return chosen

    def short(self) -> list[tuple[str, int, int]]:
        """The countries that ended under their floor because they ran dry: (country, got, floor).

        The floor gives way quietly when a country has nothing left to read — on 18 Nov the US got
        2 of its 3 reads in two runs, and nothing said why. A country still under its floor that
        never ran dry (the search stopped first) isn't short of anything.
        """
        return [
            (c, self.by_country.get(c, 0), self.floor)
            for c in self.countries
            if c in self.dry and self.by_country.get(c, 0) < self.floor
        ]

    def short_sources(self) -> list[tuple[str, int, int]]:
        """The sources that ended under their floor because they ran dry: (source, got, floor), as
        `short` does for countries (23 Nov)."""
        floor = self.source_floor
        return sorted((s, self.by_source.get(s, 0), floor) for s in self.dry_sources if self.by_source.get(s, 0) < floor)

    def split(self) -> str:
        """The reads so far as the run's log says them: "ch 4, gb 4 · google 5, reed 3", then any
        country or source that ran dry under its floor: "· us 2 of 3, reed 1 of 2, none left to
        read"."""
        places = ", ".join(f"{c} {n}" for c, n in sorted(self.by_country.items(), key=lambda x: -x[1]))
        sources = ", ".join(
            f"{s} {n}" + (f" ({self.on_summary[s]} on its summary)" if self.on_summary.get(s) else "")
            for s, n in sorted(self.by_source.items(), key=lambda x: -x[1])
        )
        dry = ", ".join(f"{c} {got} of {floor}" for c, got, floor in (*self.short(), *self.short_sources()))
        return " · ".join(part for part in (places, sources, dry and f"{dry}, none left to read") if part)


class TargetQueue:
    """A pool of postings, and one plan's record of what it sent. `client` is anything speaking
    redis-py (tests use fakeredis).

    Without a `rank`, postings are read in the order they came. With one, they are ranked when they
    are read, against the reader's CV — not when they arrive — so a pool shared by an industry holds
    nothing about any person and each person still reads their own best matches first (18 Nov).
    With a `reader`, what that person has read is kept apart from the pool (`wera:read:<reader>`)
    instead of being removed from it, so the pool stays whole for the next search, and the next
    person.
    """

    def __init__(
        self, client: Any, plan: str, *, pool: str | None = None, rank: Ranker | None = None, reader: str | None = None
    ) -> None:
        self.r = client
        self.plan = plan
        self.pool = pool or plan
        self.rank = rank
        self.reader = f"{PREFIX}read:{reader}" if reader else None
        self.queue = f"{PREFIX}pool:{self.pool}"
        self.queued = f"{PREFIX}queued:{self.pool}"
        self.order = f"{PREFIX}seq:{self.pool}"
        self.tiers = f"{PREFIX}tiers:{plan}"
        self._scores: dict[str, float] = {}

    def push(self, targets: list[Target]) -> int:
        """Add to the pool in arrival order, skipping postings already in it or recently rejected.
        Returns how many were added."""
        fresh: list[Target] = []
        for t in targets:
            key = url_key(t.url)
            if self.r.exists(f"{PREFIX}seen:{key}") or not self.r.sadd(self.queued, key):
                continue
            fresh.append(t)
        for t in fresh:
            # First come, first in the arrival order; a rank, when there is one, decides at read.
            self.r.zadd(self.queue, {json.dumps(asdict(t)): -float(self.r.incr(self.order))})
        if fresh:
            for key in (self.queue, self.queued, self.order):
                self.r.expire(key, QUEUE_TTL_SECONDS)
        return len(fresh)

    def _members(self, n: int = -1) -> list[str]:
        return list(self.r.zrevrange(self.queue, 0, n))

    def _waiting(self, accept: Callable[[Target], bool] | None) -> tuple[list[tuple[str, Target]], list[str]]:
        """The pool's postings this reader hasn't read and `accept` takes, best first; and the
        malformed entries to drop."""
        read = set(self.r.smembers(self.reader)) if self.reader else set()
        waiting: list[tuple[str, Target]] = []
        broken: list[str] = []
        for raw in self._members():
            try:
                target = Target(**json.loads(raw))
            except (TypeError, ValueError):
                broken.append(raw)  # a malformed entry is dropped, not retried for ever
                continue
            if url_key(target.url) in read or (accept is not None and not accept(target)):
                continue
            waiting.append((raw, target))
        if self.rank is not None and waiting:
            unscored = [(raw, t) for raw, t in waiting if raw not in self._scores]
            if unscored:
                scores = self.rank([(t.title, t.snippet) for _raw, t in unscored])
                self._scores.update({raw: score for (raw, _t), score in zip(unscored, scores, strict=True)})
            # Stable: equal matches keep the pool's own order (arrival, or put back to the front).
            waiting.sort(key=lambda item: -self._scores[item[0]])
        return waiting, broken

    def take(self, n: int, accept: Callable[[Target], bool] | None = None, balance: Balance | None = None) -> list[Target]:
        """The best `n` postings `accept` takes, within `balance`'s shares; the rest stay."""
        waiting, broken = self._waiting(accept)
        targets = [t for _raw, t in waiting]
        chosen = balance.choose(targets, max(n, 0)) if balance is not None else targets[: max(n, 0)]
        raws = {id(t): raw for raw, t in waiting}
        taken = [raws[id(t)] for t in chosen]
        if self.reader:
            if chosen:
                self.r.sadd(self.reader, *[url_key(t.url) for t in chosen])
                self.r.expire(self.reader, SEEN_TTL_SECONDS)
            if broken:
                self.r.zrem(self.queue, *broken)
        elif taken or broken:
            self.r.zrem(self.queue, *taken, *broken)
        return chosen

    def put_back(self, targets: list[Target]) -> int:
        """Return postings to the front of the pool, in order — read later rather than lost, when a
        cap stopped this run paying for them. Still counted as queued, so `push` won't add a copy."""
        if not targets:
            return 0
        if self.reader:
            self.r.srem(self.reader, *[url_key(t.url) for t in targets])
            return len(targets)
        top = self.r.zrevrange(self.queue, 0, 0, withscores=True)
        front = float(top[0][1]) if top else 0.0
        for i, t in enumerate(targets):
            self.r.zadd(self.queue, {json.dumps(asdict(t)): front + len(targets) - i})
        self.r.expire(self.queue, QUEUE_TTL_SECONDS)
        return len(targets)

    def peek(self, n: int = 50) -> list[Target]:
        """The next postings waiting for this reader, in the pool's order, without taking them."""
        if not self.reader:
            return [Target(**json.loads(raw)) for raw in self._members(max(n, 1) - 1)]
        rank, self.rank = self.rank, None
        try:
            return [t for _raw, t in self._waiting(None)[0][: max(n, 1)]]
        finally:
            self.rank = rank

    def size(self, accept: Callable[[Target], bool] | None = None) -> int:
        """Postings waiting for this reader, or only those `accept` takes."""
        if accept is None and not self.reader:
            return int(self.r.zcard(self.queue))
        rank, self.rank = self.rank, None  # a count needs no ranking
        try:
            return len(self._waiting(accept)[0])
        finally:
            self.rank = rank

    def note_postings(self, query: str, count: int) -> None:
        """How many postings a page-1 query returned today, known or new (SRCH-26, tier 4)."""
        key = f"{PREFIX}postings:{self.plan}"
        self.r.hset(key, query, count)
        self.r.expire(key, QUEUE_TTL_SECONDS)

    def postings_by_query(self) -> dict[str, int]:
        return {q: int(n) for q, n in (self.r.hgetall(f"{PREFIX}postings:{self.plan}") or {}).items()}

    def tiers_sent(self) -> set[int]:
        """The query tiers already sent for this plan today — what "Find more" moves past."""
        return {int(t) for t in self.r.smembers(self.tiers)}

    def mark_tier_sent(self, tier: int) -> None:
        self.r.sadd(self.tiers, str(tier))
        self.r.expire(self.tiers, QUEUE_TTL_SECONDS)

    def reject(self, url: str, reason: str) -> None:
        """The Harvester turned this posting down: don't queue it again for a week."""
        self.r.set(f"{PREFIX}seen:{url_key(url)}", reason, ex=SEEN_TTL_SECONDS)

    def is_rejected(self, url: str) -> bool:
        return bool(self.r.exists(f"{PREFIX}seen:{url_key(url)}"))

    def retire_others(self) -> int:
        """Delete every other pool and plan: a new CV or new titles mean their postings were found
        for a different question. Returns how many keys went. (`targets:*` is the list each plan
        kept before 17 Nov.)"""
        mine = {self.queue, self.queued, self.order, self.tiers, f"{PREFIX}postings:{self.plan}"}
        # A shared pool (one with readers) belongs to an industry, not a plan — later, to everyone
        # in it — so only this person's old plans go; pools expire on their own (`QUEUE_TTL_SECONDS`).
        pools = () if self.reader else (f"{PREFIX}pool:*", f"{PREFIX}queued:*", f"{PREFIX}seq:*")
        patterns = (*pools, f"{PREFIX}targets:*", f"{PREFIX}tiers:*", f"{PREFIX}postings:*")
        stale = [k for pattern in patterns for k in self.r.scan_iter(match=pattern) if k not in mine]
        if stale:
            self.r.delete(*stale)
            logfire.info("Retired {count} queue key(s) from an earlier plan", count=len(stale))
        return len(stale)


def clear_all(client: Any) -> int:
    """Every `wera:` key — the queues and the rejections. For "Clear jobs" (SRCH-27)."""
    keys = list(client.scan_iter(match=f"{PREFIX}*"))
    if keys:
        client.delete(*keys)
    return len(keys)

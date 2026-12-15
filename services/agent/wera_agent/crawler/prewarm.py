"""The nightly pre-warm (M35, 9 Dec): the day's most-asked job-API questions answered before anyone asks.

People's CVs differ but their questions don't much: a hundred accounts looking for a Graduate Data
Analyst in London ask Reed, Adzuna and Himalayas the same things. The shared answers (SRCH-33) already
make the second asker free; here, each night, the questions every account's profile would ask are
worked out the way a search works them out — titles × places (`feeds.queries_for`), each API's own
rules for which of them it is asked, its `max_searches` — and the most-asked, by how many accounts
ask, are each asked once (`harvest.prewarm.max_per_provider` an API). The day's searches then find
them in the 24-hour answers and pay nothing.

* **The key is the search's own.** Each question is put to the API's own search function, so it is
  shared under exactly the key a person's search would use. Before anything is sent, a probe guard
  catches that key, which is how two accounts' questions are known to be one.
* **Inside the scheduled reserve, for everyone**: the guard is the harvest's (`harvest.guard_for`),
  paced by the crawler's rate limiter. An answer still warm for `refresh_hours` costs nothing, not
  even a Redis read; one that would run out during the day is asked again.
* **Cache only.** Adzuna and Jooble are pre-warmed (their answers are shared, never put in the
  corpus); Careerjet never, since it needs the person searching; Arbeitnow's pages are the harvest's.
"""

import contextlib
import contextvars
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import logfire

from ..clock import now_ms
from ..config import HarvestConfig, wera
from ..schemas.profile import SearchProfile
from ..settings import get_settings
from ..sources import ats_feeds, feeds
from ..sources.feeds import adzuna, himalayas, jooble, reed, reliefweb, usajobs
from ..sources.provider_guard import ANSWERS, Guard, scheduled_run
from . import harvest
from .ratelimit import RateLimiter

# Arbeitnow's pages are read by the harvest, through the same shared answers; Careerjet needs a person.
NOT_PREWARMED = {"arbeitnow": "its pages are the harvest's", "careerjet": "it needs the person searching"}
# How a refusal or an open breaker reads (`feeds.call`): the API won't answer the rest tonight either.
STOPS = (*feeds.REFUSED_HOW.values(), "breaker open")
_UNSET: Any = object()

type Search = Callable[[Guard], tuple[list[feeds.Lead], str]]


@dataclass
class Ask:
    """One question to one API, as a search would put it, and the accounts whose searches would."""

    feed: str
    key: str  # the shared answer's key (`provider_guard.answer_key`)
    label: str
    search: Search
    accounts: set[str] = field(default_factory=set)
    order: int = 0  # when it was first met, so equal demand keeps a stable order


@dataclass
class Warmed:
    """One API's night: what was chosen, and how each was answered."""

    feed: str
    chosen: list[Ask] = field(default_factory=list)
    hows: Counter[str] = field(default_factory=Counter)
    warm: int = 0  # still answered for `refresh_hours`: not asked
    refreshed: int = 0  # answered, but running out: asked again
    stopped: str | None = None

    def summary(self) -> str:
        if not self.chosen:
            return f"{self.feed}: nothing to ask"
        hows = ", ".join(f"{n} {how}" for how, n in sorted(self.hows.items())) or "none asked"
        stop = f"; stopped: {self.stopped}" if self.stopped else ""
        return f"{self.feed}: {len(self.chosen)} chosen — {self.warm} still warm, {self.refreshed} refreshed; {hows}{stop}"


@dataclass(eq=False)
class _Probe(Guard):
    """A guard that sends nothing: it notes the key each call would be shared under."""

    keys: list[str] = field(default_factory=list)

    def shared(self, key: str, fetch: Callable[[], Any | None], *, breaker: bool = False) -> tuple[Any | None, str]:
        self.keys.append(key)
        return None, "probe"


def _key_of(feed_id: str, search: Search) -> str | None:
    probe = _Probe(None, feed_id)
    search(probe)
    return probe.keys[0] if probe.keys else None


def searches_for(profile: SearchProfile, *, at: datetime) -> list[tuple[str, str, Search]]:
    """(API, label, search) for every question this profile's search would put to an API: the asks
    `strategist.feed_asks` works out for `discover_feeds` (13 Dec, M35: one function for both, so the
    pre-warm can't drift from what a search asks), less the APIs not pre-warmed."""
    from ..nodes import strategist

    countries = harvest.countries_of(profile)
    titles = list(dict.fromkeys(str(t).strip() for t in profile.titles if str(t).strip()))
    levels = set(profile.seniority)
    graduate = bool(levels & {"graduate", "intern", "entry"})
    early = bool(levels) and levels <= {"intern", "graduate", "junior", "entry"}
    # A search without Serper skips the snippet APIs, so nobody would read their answers.
    serper = get_settings().serper_api_key is not None

    def search_of(feed_id: str, q: feeds.FeedQuery) -> Search:
        if feed_id == "jooble":
            return lambda g: jooble.search(q, g)
        if feed_id == "reed":
            return lambda g: reed.search(q, g, graduate=graduate)
        if feed_id == "usajobs":
            return lambda g: usajobs.search(q, g, pathways=bool(levels & {"graduate", "intern"}))
        if feed_id == "adzuna":
            return lambda g: adzuna.search(q, g)
        if feed_id == "himalayas":
            return lambda g: himalayas.search(q, g, early=early, now=at)
        return lambda g: reliefweb.search(q, g, countries=countries, international=True, early=early)

    _whys, asks = strategist.feed_asks(titles, countries, profile, person=None, snippets=serper)
    return [
        (feed_id, f"{feeds.FEEDS[feed_id].name} · {q.title} in {q.city or q.country.upper()}", search_of(feed_id, q))
        for feed_id, q in asks
        if feed_id not in NOT_PREWARMED
    ]


def top_asks(profiles: dict[str, SearchProfile], config: HarvestConfig, *, at: datetime) -> dict[str, list[Ask]]:
    """Each API's most-asked questions across the accounts, by how many accounts ask, at most
    `max_per_provider` an API and none asked by fewer than `min_accounts`."""
    asks: dict[str, Ask] = {}
    for account, profile in profiles.items():
        for feed_id, label, search in searches_for(profile, at=at):
            key = _key_of(feed_id, search)
            if key is None:
                continue
            ask = asks.setdefault(key, Ask(feed_id, key, label, search, order=len(asks)))
            ask.accounts.add(account)
    by_feed: dict[str, list[Ask]] = {}
    for ask in sorted(asks.values(), key=lambda a: (-len(a.accounts), a.order)):
        if len(ask.accounts) < max(config.prewarm.min_accounts, 1):
            continue
        chosen = by_feed.setdefault(ask.feed, [])
        if len(chosen) < max(config.prewarm.max_per_provider, 0):
            chosen.append(ask)
    return by_feed


def _seconds_left(redis: Any | None, asks: list[Ask]) -> list[int]:
    """How long each ask's shared answer has left (-2: none), in one round trip."""
    if redis is None or not asks:
        return [-2] * len(asks)
    try:
        pipe = redis.pipeline(transaction=False)
        for ask in asks:
            pipe.ttl(f"{ANSWERS}{ask.key}")
        return [int(t) if isinstance(t, int) else -2 for t in pipe.execute()]
    except Exception:  # noqa: BLE001 — not knowing, every ask goes through its guard, which knows
        return [-2] * len(asks)


def _warm(feed_id: str, asks: list[Ask], *, redis: Any | None, config: HarvestConfig, turn: Callable[[str], bool]) -> Warmed:
    out = Warmed(feed_id, chosen=asks)
    refresh = config.prewarm.refresh_hours * 3600
    guard = harvest.guard_for(redis, feed_id)
    with scheduled_run(), feeds.paced(turn):
        for ask, left in zip(asks, _seconds_left(redis, asks), strict=True):
            if left > refresh:
                out.warm += 1
                continue
            if left > 0 and redis is not None:
                # Answered, but it would run out during the day: asked again now, while it's cheap to.
                with contextlib.suppress(Exception):
                    redis.delete(f"{ANSWERS}{ask.key}")
                out.refreshed += 1
            try:
                _leads, how = ask.search(guard)
            except Exception as exc:  # noqa: BLE001 — one question that raised never costs the night the rest
                logfire.warn("Pre-warm couldn't ask {label}: {error}", label=ask.label, error=type(exc).__name__)
                how = "error"
            out.hows[how] += 1
            if how.startswith(STOPS):
                out.stopped = how
                break
    return out


def run(
    *,
    dry_run: bool = False,
    redis: Any = _UNSET,
    limiter: RateLimiter | None = None,
    config: HarvestConfig | None = None,
    now: int | None = None,
) -> dict[str, Warmed]:
    """`wera prewarm`, and the nightly job: each API's top asks, one API per thread (they are different
    hosts), each ask once. `dry_run` works out the asks and sends nothing."""
    cfg = config or wera().harvest
    redis = ats_feeds.shared_redis() if redis is _UNSET else redis
    at = datetime.fromtimestamp((now_ms() if now is None else now) / 1000, tz=UTC)
    profiles = harvest.account_profiles()
    with logfire.span("job-API pre-warm", accounts=len(profiles), dry_run=dry_run) as span:
        chosen = top_asks(profiles, cfg, at=at)
        if dry_run:
            return {feed_id: Warmed(feed_id, chosen=asks) for feed_id, asks in chosen.items()}
        turn = harvest.turn_from(limiter or harvest.limiter_for(redis, cfg))
        with ThreadPoolExecutor(max_workers=max(1, len(chosen)), thread_name_prefix="prewarm") as pool:
            futures = {
                feed_id: pool.submit(contextvars.copy_context().run, _warm, feed_id, asks, redis=redis, config=cfg, turn=turn)
                for feed_id, asks in chosen.items()
            }
            out = {feed_id: future.result() for feed_id, future in futures.items()}
        span.set_attributes(
            {f"{feed_id}.{how}": n for feed_id, warmed in out.items() for how, n in warmed.hows.items()}
            | {"chosen": sum(len(a) for a in chosen.values())}
        )
    for warmed in out.values():
        logfire.info("Pre-warm {summary}", summary=warmed.summary())
    return out

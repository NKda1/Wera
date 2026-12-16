"""The job APIs harvested in bulk into the corpus (M35, 9 Dec): once a day, for everyone.

Until now Himalayas and Arbeitnow were read only inside a person's search, one question at a time,
and what they said lived in that account's own rows. Here each is read once a day into the shared
`postings` corpus (`source_kind="feed"`, `vendor` the API, `board_token` where it was read for), so
the matcher can hand every account its share without one more call:

* **Himalayas** — its browse list, newest first, 20 a page by `offset`, until a page holds nothing
  the corpus doesn't already have (or `harvest.feeds.himalayas.max_pages`). Expired jobs and jobs
  older than its 21 days are left out, the apply link is kept as given (their terms), and a posting
  whose `expiryDate` has passed is closed.
* **Arbeitnow** — the feed's latest pages, the ones its searches read (`feeds.arbeitnow.max_pages`),
  through the same shared answers: the day's searches then read them free.
* **Reed** and **USAJOBS** — only when some account looks in the UK or the US. Reed by the roles
  most asked for there, nationwide, with a details call for each posting the corpus doesn't hold yet
  (`max_details`); USAJOBS by its last `days` of postings, all of them.
* **Never Adzuna, Careerjet or Jooble**: their links are paid clicks, and Careerjet needs the person
  searching. They are only ever kept as shared answers (`crawler.prewarm`).

Every call goes through its API's guard — the breaker, and the day's meter inside the scheduled
reserve, counted for everyone rather than as one account's share (`Guard.pooled`) — and waits for its
host's turn from the crawler's rate limiter (`feeds.paced`). Each API's `feeds:` switch and
`terms_reviewed_on` gate it as they gate a search.

The corpus is written as the crawler writes it (`snapshot.upsert`): a new posting inserted, a changed
one updated, one merely seen again left alone. A feed's list is never whole, so nothing is closed for
being missing; a posting closes when its closing date passes or it is older than `max_age_days`.
Postings are built as a search's Harvester builds a job API's (`harvest._checked`, `_from_api`), so a
corpus posting and a searched one are the same job.
"""

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import logfire
from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from ..clock import iso, now_ms
from ..config import HarvestConfig, HarvestFeed, wera
from ..db.models import PostingRow, ProfileRow
from ..db.session import transaction
from ..domain import dedupe, places
from ..domain.filters import DAY_MS
from ..http import host_of
from ..schemas.jobs import Job
from ..schemas.profile import SearchProfile
from ..services import kill
from ..sources import ats_feeds, feeds
from ..sources.feeds import arbeitnow, himalayas, reed, usajobs
from ..sources.harvest import _checked, _from_api
from ..sources.provider_guard import Guard, scheduled_run
from ..sources.targets import Target
from ..tenancy import LOCAL, PLATFORM
from . import snapshot
from .ratelimit import RateLimiter

# The job APIs harvested, in the order a run reads them.
HARVESTED = ("himalayas", "arbeitnow", "reed", "usajobs")
# Never harvested, and why: cache only (the pre-warm).
CACHE_ONLY = {
    "adzuna": "pay-per-click: its links are paid clicks, so its answers are only ever shared, never kept",
    "jooble": "pay-per-click: its links are paid clicks, so its answers are only ever shared, never kept",
    "careerjet": "it needs the person searching (their IP and browser) on every call",
}
# Where each harvest is read for: the corpus's `board_token`, so a snapshot compares a feed with itself.
HIMALAYAS_TOKEN = "remote"  # every Himalayas job is remote, open to the countries it lists
ARBEITNOW_TOKENS = {arbeitnow.FEED: "eu", arbeitnow.FEED_UK: "gb"}
# The countries Reed and USAJOBS have jobs in: harvested only when an account looks there.
BY_COUNTRY = {"reed": "gb", "usajobs": "us"}
REED_PAGE = reed.PER_SEARCH
USAJOBS_PAGE = 500  # USAJOBS' most a page
# Keys looked up per `IN (…)`.
CHUNK = 500
_UNSET: Any = object()


@dataclass
class FeedRun:
    """What one API's harvest did, for the CLI, the logs and the tests."""

    feed: str
    skipped: str | None = None
    calls: Counter[str] = field(default_factory=Counter)  # how each call was answered
    pages: int = 0
    read: int = 0  # postings the answers listed
    kept: int = 0  # postings that passed the checks and were handed to the corpus
    dropped: Counter[str] = field(default_factory=Counter)  # postings left out, by why
    inserted: int = 0
    updated: int = 0
    reopened: int = 0
    closed: int = 0
    stopped: str | None = None  # why it stopped reading
    plan: list[str] = field(default_factory=list)  # a dry run's: what it would ask

    def add(self, outcome: snapshot.Outcome) -> None:
        self.inserted += outcome.inserted
        self.updated += outcome.updated
        self.reopened += outcome.reopened

    def summary(self) -> str:
        if self.skipped:
            return f"{self.feed}: skipped — {self.skipped}"
        if self.plan:
            return f"{self.feed}: would ask " + "; ".join(self.plan)
        calls = ", ".join(f"{n} {how}" for how, n in sorted(self.calls.items())) or "no calls"
        dropped = f"; left out {dict(self.dropped)}" if self.dropped else ""
        stop = f"; stopped: {self.stopped}" if self.stopped else ""
        return (
            f"{self.feed}: {self.pages} page(s) ({calls}), {self.read} read, {self.kept} kept — "
            f"{self.inserted} new, {self.updated} changed, {self.reopened} reopened, {self.closed} closed{dropped}{stop}"
        )


# -- who is asking: every account's profile, read-only ----------------------------------------------


def account_profiles() -> dict[str, SearchProfile]:
    """Every account's search profile, read in one query. A profile that no longer validates is left out
    (and said so): one account's old data never stops the harvest for the rest."""
    with transaction(LOCAL) as session:
        rows = session.execute(select(ProfileRow.user_id, ProfileRow.data).execution_options(all_accounts=True)).all()
    out: dict[str, SearchProfile] = {}
    for account, data in rows:
        try:
            out[account] = SearchProfile.model_validate(data)
        except ValueError:
            logfire.warn("Harvest left out an account whose search profile doesn't validate", account=account)
    return out


def countries_of(profile: SearchProfile) -> list[str]:
    """The countries a profile's searches ask in, lower case: the Strategist's (`target_countries`)."""
    return [c.lower() for c in places.searched(places.where(profile.countries, profile.locations)).countries]


def targeted(profiles: Iterable[SearchProfile]) -> set[str]:
    return {c for profile in profiles for c in countries_of(profile)}


def wanted_roles(profiles: Iterable[SearchProfile], country: str) -> list[str]:
    """The roles (titles without their level words, `feeds.split_level`) the accounts looking in `country`
    ask for, most-asked first — each account counted once a role — then in the order first met."""
    counts: Counter[str] = Counter()
    first: dict[str, str] = {}
    for profile in profiles:
        if country not in countries_of(profile):
            continue
        mine: set[str] = set()
        for title in profile.titles:
            role = feeds.split_level(str(title))[0].strip()
            folded = " ".join(role.casefold().split())
            if role and folded not in mine:
                mine.add(folded)
                counts[folded] += 1
                first.setdefault(folded, role)
    # A stable sort: roles asked by as many accounts keep the order they were first met in.
    return [first[k] for k in sorted(first, key=lambda k: -counts[k])]


# -- the guard and the pace -------------------------------------------------------------------------


def guard_for(redis: Any | None, feed_id: str) -> Guard:
    """An API's guard for work done once for everyone: the scheduled reserve, no account's share."""
    return Guard(redis, feed_id, account=PLATFORM, scheduled=True, pooled=True)


def limiter_for(redis: Any | None, config: HarvestConfig | None = None) -> RateLimiter:
    """The crawler's rate limiter, with the API hosts' pace (`harvest.hosts`) over the crawler's own."""
    crawler = wera().crawler
    hosts = {**crawler.hosts, **(config or wera().harvest).hosts}
    return RateLimiter(redis, crawler.model_copy(update={"hosts": hosts}))


def turn_from(limiter: RateLimiter) -> Callable[[str], bool]:
    """`feeds.paced`'s turn: the URL's host's, from `limiter`."""
    return lambda url: limiter.acquire(host_of(url))


# -- the corpus --------------------------------------------------------------------------------------


def _held(session: Session, keys: Iterable[str]) -> dict[str, tuple[str, str | None]]:
    """The keys the corpus already holds, each with the (vendor, board) that holds it."""
    wanted = sorted(set(keys))
    out: dict[str, tuple[str, str | None]] = {}
    for start in range(0, len(wanted), CHUNK):
        rows = session.execute(
            select(PostingRow.key, PostingRow.vendor, PostingRow.board_token).where(
                PostingRow.key.in_(wanted[start : start + CHUNK])
            )
        ).all()
        out.update({key: (vendor, token) for key, vendor, token in rows})
    return out


def held(keys: Iterable[str]) -> dict[str, tuple[str, str | None]]:
    with transaction() as session:
        return _held(session, keys)


def write(run: FeedRun, token: str, jobs: dict[str, Job], *, now: int) -> None:
    """A harvest's postings into the corpus under (`run.feed`, `token`), by the crawler's rules. A key
    another source already holds (the same apply link from another API, say) is left with it: the corpus
    keeps one posting once."""
    if not jobs:
        return
    with transaction() as session:
        holders = _held(session, jobs)
        mine = {k: j for k, j in jobs.items() if holders.get(k, (run.feed, token)) == (run.feed, token)}
        if foreign := len(jobs) - len(mine):
            run.dropped["held by another source"] += foreign
        run.kept += len(mine)
        run.add(
            snapshot.upsert(session, run.feed, token, mine, now_ms=now, close_missing=False, source_kind=snapshot.SOURCE_FEED)
        )


def close_stale(session: Session, vendor: str, *, now: int, max_age_days: int) -> int:
    """Closes `vendor`'s open feed postings whose closing date has passed (Himalayas' `expiryDate`,
    Reed's and USAJOBS' closing dates) or that are older than `max_age_days` — SRCH-24's window, past
    which no search shows them. A feed never lists every job, so absence closes nothing. One UPDATE."""
    stamp = iso(now)
    oldest = iso(now - max(max_age_days, 1) * DAY_MS)
    stale = or_(
        and_(PostingRow.closes_at.is_not(None), PostingRow.closes_at < stamp[:10]),
        and_(PostingRow.posted_at.is_not(None), PostingRow.posted_at < oldest),
    )
    result = session.execute(
        update(PostingRow)
        .where(
            PostingRow.vendor == vendor,
            PostingRow.source_kind == snapshot.SOURCE_FEED,
            PostingRow.closed_at.is_(None),
            stale,
        )
        .values(closed_at=stamp, changed_at=stamp)
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)


def job_of(feed_id: str, card: dict[str, Any] | None, now: int) -> tuple[Job | None, str]:
    """A job API's card as the job a search's Harvester would make of it (SRCH-23's checks, then what
    the API knows that a page doesn't), or why not."""
    if not isinstance(card, dict):
        return None, "unreadable"
    url = str(card.get("url") or "").strip()
    if not url or not str(card.get("title") or "").strip():
        return None, "no apply link"
    target = Target(
        url,
        host_of(url).removeprefix("www."),
        "feed",
        f"harvest: {feed_id}",
        0,
        str(card["title"]),
        "",
        card.get("postedAt"),
        via=feed_id,
        payload={"card": card},
    )
    job, reason = _checked(card, target, now)
    if job is None:
        return None, reason
    _from_api(job, card, target)
    if job.location.country is None and feed_id in BY_COUNTRY:
        # Reed's and USAJOBS' places don't always name a country ("Multiple Locations"); each lists one.
        job.location = job.location.model_copy(update={"country": BY_COUNTRY[feed_id].upper()})
    return job, ""


def _keyed(feed_id: str, cards: Iterable[dict[str, Any] | None], run: FeedRun, now: int) -> dict[str, Job]:
    out: dict[str, Job] = {}
    for card in cards:
        job, why = job_of(feed_id, card, now)
        if job is None:
            run.dropped[why] += 1
            continue
        out.setdefault(dedupe.key_for(job), job)
    return out


def _call(run: FeedRun, guard: Guard, url: str, **kwargs: Any) -> Any | None:
    """One call, counted on the run; None (with `run.stopped` saying why) when it got no answer."""
    data, how = feeds.call(guard, run.feed, url, **kwargs)
    run.calls[how] += 1
    if data is None:
        run.stopped = how
    else:
        run.pages += 1
    return data


# -- each API ----------------------------------------------------------------------------------------


def _himalayas(guard: Guard, cfg: HarvestFeed, *, now: int) -> FeedRun:
    run = FeedRun("himalayas")
    at = datetime.fromtimestamp(now / 1000, tz=UTC)
    jobs: dict[str, Job] = {}
    for page in range(max(cfg.max_pages, 0)):
        offset = page * himalayas.BROWSE_PAGE
        data = _call(
            run,
            guard,
            himalayas.BROWSE,
            params={"limit": himalayas.BROWSE_PAGE, "offset": offset},
            headers=himalayas._headers(),
            # Nobody else asks for a browse page: it goes into the corpus, not into Redis.
            remember=False,
        )
        if data is None:
            break
        items = [i for i in (data.get("jobs") or []) if isinstance(i, dict)] if isinstance(data, dict) else []
        if not items:
            run.stopped = "the list ended"
            break
        run.read += len(items)
        fresh = [i for i in items if himalayas._fresh(i, at)]
        run.dropped["expired or older than 21 days"] += len(items) - len(fresh)
        found = _keyed("himalayas", (himalayas.card_of(i, country=_only_country(i)) for i in fresh), run, now)
        known = held(found)
        new = [k for k in found if k not in known and k not in jobs]
        jobs.update(found)
        if not fresh and all(_older(i, at) for i in items):
            run.stopped = "older than 21 days from here on"  # newest first: every later page is older still
            break
        if found and not new:
            run.stopped = "a page the corpus already holds"
            break
        total = data.get("totalCount")
        if isinstance(total, int) and offset + himalayas.BROWSE_PAGE >= total:
            run.stopped = "the list ended"
            break
    else:
        run.stopped = f"the page cap ({cfg.max_pages})"
    write(run, HIMALAYAS_TOKEN, jobs, now=now)
    return run


def _only_country(item: dict[str, Any]) -> str | None:
    """The one country a Himalayas job is open to, when it lists exactly one: its card's country then.
    Open to several, or anywhere, it belongs to none (its place says which)."""
    codes: set[str] = set()
    for r in item.get("locationRestrictions") or []:
        code = str(r.get("alpha2") or "") if isinstance(r, dict) else ""
        name = str((r.get("name") if isinstance(r, dict) else r) or "")
        codes.add((code or places.country_code(name) or "").lower())
    codes.discard("")
    return next(iter(codes)) if len(codes) == 1 else None


def _older(item: dict[str, Any], at: datetime) -> bool:
    posted = himalayas._when(item.get("pubDate"))
    return posted is not None and posted < at - himalayas.MAX_AGE


def _arbeitnow(guard: Guard, *, gb: bool, now: int) -> FeedRun:
    """The feed's latest pages — those a search reads, through the same shared answers — into the corpus.
    The UK's feed only when an account looks in the UK, as a search reads it."""
    run = FeedRun("arbeitnow")
    at = datetime.fromtimestamp(now / 1000, tz=UTC)
    pages = feeds.config("arbeitnow").max_pages
    for url in [arbeitnow.FEED, *([arbeitnow.FEED_UK] if gb else [])]:
        items: list[dict[str, Any]] = []
        for page in range(1, max(pages, 0) + 1):
            data = _call(run, guard, url, params={"page": page})
            rows = data.get("data") if isinstance(data, dict) else None
            if not isinstance(rows, list) or not rows:
                break
            items += [row for row in rows if isinstance(row, dict)]
            if not (data.get("links") or {}).get("next"):
                break
        run.read += len(items)
        fresh = [i for i in items if arbeitnow._fresh(i, at)]
        run.dropped["older than 21 days"] += len(items) - len(fresh)
        cards = (arbeitnow.card_of(i, countries=set(feeds.EVERYWHERE)) for i in fresh)
        write(run, ARBEITNOW_TOKENS[url], _keyed("arbeitnow", cards, run, now), now=now)
    return run


def _reed(guard: Guard, cfg: HarvestFeed, roles: list[str], *, now: int, max_age_days: int) -> FeedRun:
    """The UK's most-wanted roles, nationwide, newest pages first; a details call (shared, so a search
    that queues the same posting reads it free) for each posting the corpus doesn't hold yet."""
    run = FeedRun("reed")
    oldest = iso(now - max_age_days * DAY_MS)[:10]
    details_left = max(cfg.max_details, 0)
    jobs: dict[str, Job] = {}
    answering = True
    for role in roles[: max(cfg.max_queries, 0)]:
        for page in range(max(cfg.max_pages, 0)):
            data = _call(
                run,
                guard,
                reed.SEARCH,
                params={"keywords": role, "resultsToTake": REED_PAGE, "resultsToSkip": page * REED_PAGE},
                auth=reed._auth(),
                remember=False,
            )
            if data is None:
                # Refused, throttled, a breaker or a failure: the next role would fare no better today.
                answering = False
                break
            rows = [r for r in (data.get("results") or []) if isinstance(r, dict) and r.get("jobId") and r.get("jobUrl")]
            if not rows:
                break
            run.read += len(rows)
            fresh = [r for r in rows if (reed.uk_date(r.get("date")) or oldest) >= oldest]
            run.dropped["older than 21 days"] += len(rows) - len(fresh)
            keyed = {_reed_key(r): r for r in fresh}
            known = held(keyed)
            new = [k for k in keyed if k not in known and k not in jobs]
            for key in new:
                if details_left <= 0:
                    run.dropped["past the day's details"] += 1
                    continue
                details_left -= 1
                card = reed.read({"jobId": keyed[key]["jobId"]}, guard)
                job, why = job_of("reed", card, now)
                if job is None:
                    run.dropped[why] += 1
                    continue
                jobs.setdefault(dedupe.key_for(job), job)
            if not new or len(rows) < REED_PAGE:
                break  # nothing new on this page, or the last page: the next role
        if not answering:
            break
    write(run, BY_COUNTRY["reed"], jobs, now=now)
    return run


def _reed_key(row: dict[str, Any]) -> str:
    """A search row's corpus key, before its details are read: the key its job will have (its link's)."""
    city = str(row.get("locationName") or "").split(",")[0].strip() or None
    return dedupe.dedupe_key(
        ats=None,
        apply_url=str(row.get("jobUrl") or ""),
        company=str(row.get("employerName") or ""),
        title=str(row.get("jobTitle") or ""),
        city=city,
    )


def _usajobs(guard: Guard, cfg: HarvestFeed, *, now: int) -> FeedRun:
    """Every federal job posted in the last `days`, newest first, 500 a page, each with its whole text."""
    run = FeedRun("usajobs")
    cards: list[dict[str, Any]] = []
    for page in range(1, max(cfg.max_pages, 0) + 1):
        data = _call(
            run,
            guard,
            usajobs.SEARCH,
            params={
                "DatePosted": max(cfg.days, 1),
                "ResultsPerPage": USAJOBS_PAGE,
                "Fields": "Full",
                "Page": page,
                "SortField": "opendate",
                "SortDirection": "desc",
            },
            headers=usajobs._headers(),
            remember=False,
        )
        if data is None:
            break
        result = (data.get("SearchResult") or {}) if isinstance(data, dict) else {}
        items = result.get("SearchResultItems") if isinstance(result, dict) else None
        descriptors = [
            item["MatchedObjectDescriptor"]
            for item in (items if isinstance(items, list) else [])
            if isinstance(item, dict) and isinstance(item.get("MatchedObjectDescriptor"), dict)
        ]
        if not descriptors:
            run.stopped = "the list ended"
            break
        run.read += len(descriptors)
        cards += [usajobs.card_of(job) for job in descriptors if job.get("PositionURI")]
        pages = (result.get("UserArea") or {}).get("NumberOfPages") if isinstance(result, dict) else None
        if len(descriptors) < USAJOBS_PAGE or (str(pages).isdigit() and page >= int(str(pages))):
            run.stopped = "the list ended"
            break
    else:
        run.stopped = f"the page cap ({cfg.max_pages})"
    write(run, BY_COUNTRY["usajobs"], _keyed("usajobs", cards, run, now), now=now)
    return run


# -- a run -------------------------------------------------------------------------------------------


def why_not(feed_id: str, config: HarvestConfig, looked_in: set[str]) -> str | None:
    """Why `feed_id` isn't harvested today, or None when it is."""
    if feed_id in CACHE_ONLY:
        return f"never harvested: {CACHE_ONLY[feed_id]}"
    if feed_id not in HARVESTED:
        return "not a job API WERA harvests"
    if not config.feeds.get(feed_id, HarvestFeed()).enabled:
        return f"harvest.feeds.{feed_id}.enabled is false in config/wera.yaml"
    countries = set(feeds.FEEDS[feed_id].countries)
    if feed_id in BY_COUNTRY:
        if BY_COUNTRY[feed_id] not in looked_in:
            return f"no account looks in {BY_COUNTRY[feed_id].upper()}"
        countries = {BY_COUNTRY[feed_id]}
    return feeds.skipped(feed_id, countries=countries, person=None)


def run(
    *,
    only: str | None = None,
    dry_run: bool = False,
    redis: Any = _UNSET,
    limiter: RateLimiter | None = None,
    now: int | None = None,
    config: HarvestConfig | None = None,
) -> list[FeedRun]:
    """`wera harvest`, and the daily job: each API harvested in turn (or `only` one), inside the
    scheduled reserve and at each host's pace. `dry_run` asks nothing and writes nothing: it says what
    would be asked."""
    # 15 Dec (M45): an admin's kill switch (`services.kill`): every API skipped, nothing asked, and the
    # scheduled run recorded as skipped.
    if not dry_run and kill.killed("harvest"):
        from ..services import job_runs

        if (tracked := job_runs.current()) is not None:
            tracked.skip(kill.words("harvest"))
        return [FeedRun(feed_id, skipped=kill.words("harvest")) for feed_id in ([only] if only else HARVESTED)]
    cfg = config or wera().harvest
    redis = ats_feeds.shared_redis() if redis is _UNSET else redis
    at = now_ms() if now is None else now
    profiles = list(account_profiles().values())
    looked_in = targeted(profiles)
    out: list[FeedRun] = []
    pace = turn_from(limiter or limiter_for(redis, cfg))
    with logfire.span("job-API harvest", only=only, dry_run=dry_run) as span, scheduled_run(), feeds.paced(pace):
        for feed_id in [only] if only else HARVESTED:
            if why := why_not(feed_id, cfg, looked_in):
                out.append(FeedRun(feed_id, skipped=why))
                continue
            feed_cfg = cfg.feeds.get(feed_id, HarvestFeed())
            roles = wanted_roles(profiles, "gb")[: max(feed_cfg.max_queries, 0)] if feed_id == "reed" else []
            if dry_run:
                out.append(FeedRun(feed_id, plan=_plan(feed_id, feed_cfg, roles, gb="gb" in looked_in)))
                continue
            guard = guard_for(redis, feed_id)
            with logfire.span("harvest {feed}", feed=feed_id) as one:
                try:
                    if feed_id == "himalayas":
                        got = _himalayas(guard, feed_cfg, now=at)
                    elif feed_id == "arbeitnow":
                        got = _arbeitnow(guard, gb="gb" in looked_in, now=at)
                    elif feed_id == "reed":
                        got = _reed(guard, feed_cfg, roles, now=at, max_age_days=cfg.max_age_days)
                    else:
                        got = _usajobs(guard, feed_cfg, now=at)
                except Exception as exc:  # noqa: BLE001 — one API that raised never costs the others their day
                    logfire.exception("The {feed} harvest failed", feed=feed_id)
                    got = FeedRun(feed_id, stopped=f"failed: {type(exc).__name__}")
                with transaction() as session:
                    got.closed = close_stale(session, feed_id, now=at, max_age_days=cfg.max_age_days)
                one.set_attributes(
                    {
                        "pages": got.pages,
                        "read": got.read,
                        "kept": got.kept,
                        "inserted": got.inserted,
                        "updated": got.updated,
                        "closed": got.closed,
                        "stopped": got.stopped or "",
                    }
                )
            out.append(got)
        span.set_attributes({"inserted": sum(r.inserted for r in out), "calls": sum(sum(r.calls.values()) for r in out)})
    for got in out:
        logfire.info("Harvest {summary}", summary=got.summary())
    return out


def _plan(feed_id: str, cfg: HarvestFeed, roles: list[str], *, gb: bool) -> list[str]:
    if feed_id == "himalayas":
        return [f"its newest jobs, up to {cfg.max_pages} page(s) of {himalayas.BROWSE_PAGE}"]
    if feed_id == "arbeitnow":
        pages = feeds.config("arbeitnow").max_pages
        return [f"{pages} page(s) of its feed", *([f"{pages} page(s) of its UK feed"] if gb else [])]
    if feed_id == "reed":
        return [f'"{role}" in the UK, up to {cfg.max_pages} page(s)' for role in roles] + [
            f"at most {cfg.max_details} details call(s)"
        ]
    return [f"the last {cfg.days} day(s) of postings, up to {cfg.max_pages} page(s) of {USAJOBS_PAGE}"]

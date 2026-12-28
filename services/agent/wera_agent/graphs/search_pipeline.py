"""The search pipeline (SRCH-20): Strategist → Redis → Harvester → fit scoring, in that order.

Every board search runs through `run`, whether a person clicked "Search now", the schedule fired,
or "Find more" asked for the next few. The order is the point, and it is enforced here rather
than left to each caller:

1. **Plan.** The Strategist's queries for the current CV and profile (`Store.search_queries`),
   refreshed first if the CV or profile has changed since the plan was made.
2. **Discover.** The queries go to Serper a tier at a time; results are classified, pages of
   results are read for their links, and postings are queued in Redis (`strategist.discover`).
3. **Harvest.** Queued postings are read a few at a time, free rungs first, and checked
   (`sources.harvest`). Nothing reaches stage 4 that wasn't classified a posting.
4. **Score.** The jobs that passed are filtered and scored (`intake.judge`, `only_these`).

**8–12 (SRCH-26).** Stages 3–4 repeat until `surface.max` jobs are scored, then the run stops and
what it didn't read stays queued. If the queue runs dry first and fewer than `surface.min` are
scored, stage 2 sends the plan's next tier and stages 3–4 go on — until `min` is reached or
something stops it, which the run then names: the Serper limit, the week's Firecrawl credits,
today's scoring limit, or no more searches in the plan. It never pads with weak results.

**Find more** starts from what is already waiting: jobs saved but never scored, then the queue,
then the tiers this plan hasn't sent yet.

**Short of 8, the previews (22 Nov).** A search — or "Find more" — that has read everything it
queued and has nothing left to send, still under `surface.min`, reads its best previews in full,
best match first, until it has 8 or its budgets end (`_read_short`): a hunted link is read where it
is, a job API's lead or an aggregator's copy with a lookup from the search's one allowance
(`lookups_per_search`), and every read is scored within the day's limit (MATCH-05). At its end,
the hunted links still queued — the ones this search didn't read — become previews themselves.
Since the evening of 22 Nov: each ticked country's floor first, a good match with no lookup left
scored on its summary, and a preview read counted as found by this search (`Store.upsert_jobs`).
"""

import contextvars
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

import logfire

from ..config import sites, wera
from ..db.session import engine as db_engine
from ..db.session import transaction
from ..domain.dedupe import canonical_url
from ..errors import ApiError
from ..nodes import prefilter, strategist
from ..settings import get_settings
from ..sources import feeds, harvest, hunt, rotation, targets
from ..sources.firecrawl_search import FirecrawlSearch, SearchCaps, SearchOutcome
from ..sources.provider_guard import Guard
from ..sources.serper import Serper
from ..tenancy import carried
from . import intake

if TYPE_CHECKING:
    from ..match import corpus_first
    from ..sources.crawl_cache import CrawlCache

type Mode = Literal["search", "more"]

# UX-01: a board search's steps, in order, each owning a slice of its bar (`search_progress` in
# config/wera.yaml), and the phase each reports as.
STAGES: tuple[str, ...] = ("planning", "apis", "searching", "reading")
PHASE_OF = {"planning": "planning", "apis": "apis", "searching": "searching", "reading": "harvesting"}
# How often a step that waits on one long call (the Strategist's plan) moves its bar.
PACE_SECONDS = 2.0
# 22 Nov: a short search's previews, read this many at once, and at most this many a search — the
# read budget on top of the lookups' and the day's scoring limit. A round is about what one more
# round of the queue would have read; three of them is about a search's worth of misses.
PREVIEW_ROUND = 8
PREVIEW_READS = 24
# How a posting was read, as the run's log says it.
READ_HOW = {
    "json-ld": "from the page's job data",
    "model": "by the fast model",
    "firecrawl": "by a paid scrape",
    "cache": "from the crawl cache",
    "feed": "from the job API",
    "ats-feed": "from the employer's own feed",
    "json-ld-rendered": "from the page's job data after rendering it",
    "browser": "after rendering the page",
}


def _read_how(path: str) -> str:
    if path in READ_HOW:
        return READ_HOW[path]
    if path in feeds.FEEDS:
        return f"from {feeds.FEEDS[path].name}'s API"
    return path.replace("-", " ")


class Bar:
    """A board search's own bar (UX-01, 17 Nov).

    The bar used to have no number and one line of detail — "the job APIs", "tier 1 · 15
    searches" — that stood for a minute at a time, so nobody watching could tell what was
    happening or whether it had stopped. Each step now reports how far through itself it is, in a
    sentence naming what it is doing, and adds a line to the run's log when it finishes.
    """

    def __init__(self, run_ids: dict[str, str]) -> None:
        self.run_ids = run_ids
        shares = wera().search_progress
        self.edges: dict[str, tuple[float, float]] = {}
        at = 0.0
        for stage in STAGES:
            share = getattr(shares, stage)
            self.edges[stage] = (at, at + share)
            at += share

    def at(self, stage: str, fraction: float, detail: str, *, done: int | None = None, total: int | None = None) -> None:
        lo, hi = self.edges[stage]
        part = min(max(fraction, 0.0), 1.0)
        intake.report(
            self.run_ids,
            phase=PHASE_OF[stage],
            progress=lo + (hi - lo) * part,
            stage=part,
            detail=detail,
            done=done,
            total=total,
        )

    def step(self, stage: str) -> "strategist.Step":
        """What a stage's own code calls with (fraction, sentence, done, total)."""
        return lambda fraction, detail, done, total: self.at(stage, fraction, detail, done=done, total=total)

    def done(self, stage: str, message: str, started: float) -> None:
        """The step finished: its end of the bar, and a line in the run's log."""
        lo, hi = self.edges[stage]
        intake.report(
            self.run_ids,
            phase=PHASE_OF[stage],
            progress=hi,
            stage=1.0,
            detail=message,
            note=message,
            took_ms=int((time.monotonic() - started) * 1000),
        )

    @contextmanager
    def pacing(self, stage: str, detail: str, *, expected_s: float) -> Iterator[None]:
        """Moves the stage's bar while one long call runs, from how long that call usually takes.

        Held at 95% of the stage until the call answers, and saying how long it has been — a bar
        frozen at 3% for 115 seconds, as the Strategist's plan was on 16 Nov, reads as a hang.
        """
        started = time.monotonic()
        stop = threading.Event()

        def beat() -> None:
            while not stop.wait(PACE_SECONDS):
                waited = time.monotonic() - started
                usually = f", usually {round(expected_s)} s" if waited > expected_s else ""
                self.at(stage, min(0.95, waited / max(expected_s, 1.0)), f"{detail} · {round(waited)} s{usually}")

        self.at(stage, 0.0, detail)
        pacer = threading.Thread(target=carried(beat), name="search-pace", daemon=True)
        pacer.start()
        try:
            yield
        finally:
            stop.set()
            pacer.join(timeout=PACE_SECONDS)


@dataclass
class Piped:
    """What one pipeline run did. `intake.run` writes it onto the board search's row."""

    queries: int = 0
    results: int = 0
    kinds: Counter = field(default_factory=Counter)
    listings_read: int = 0
    # SRCH-22 (21 Nov): what the hunter did across the search's tiers.
    hunted: hunt.Hunted = field(default_factory=hunt.Hunted)
    tiers: list[int] = field(default_factory=list)
    read: int = 0
    by_path: Counter = field(default_factory=Counter)
    rejected: Counter = field(default_factory=Counter)
    surfaced: int = 0
    new_ids: set[str] = field(default_factory=set)
    queued: int = 0
    spend: SearchOutcome = field(default_factory=SearchOutcome)
    errors: list[tuple[str, str]] = field(default_factory=list)
    # Why the run stopped short of `surface.min`, in words; None when it didn't.
    short: str | None = None
    # Countries that ran dry under their floor, as "us 2 of 3" (SRCH-26, 19 Nov).
    dry: list[str] = field(default_factory=list)
    # Sources that ran dry under their floor, as "reed 1 of 2" (SRCH-26, 23 Nov).
    sources_dry: list[str] = field(default_factory=list)
    # SRCH-31/32: what each job API did — searches, leads, queued, or why it was skipped.
    feeds: dict[str, dict[str, object]] = field(default_factory=dict)
    # 20 Nov: the job APIs' leads by what became of them (`strategist.FeedDiscovery`).
    leads: dict[str, int] = field(default_factory=dict)
    # UPSK-06: what the near-miss pass read (`services.near_misses.Captured`).
    near_misses: object | None = None
    # 22 Nov: previews saved this run — aggregators' copies the lookups didn't reach, and hunted
    # links it didn't read — and previews it read in full because it was short.
    previews_saved: int = 0
    previews_read: int = 0
    # 22 Nov, for the log: scored under the fit bar, and new on the list with no score yet.
    under_bar: int = 0
    unscored: int = 0
    # 13 Dec (M35): what corpus-first read and found (`_corpus_first`); empty when it didn't run.
    corpus: dict[str, int] = field(default_factory=dict)

    @property
    def partial(self) -> bool:
        return self.short is not None or self.spend.partial


def run(
    run_ids: dict[str, str],
    *,
    now: int,
    caps: SearchCaps,
    cache: "CrawlCache | None" = None,
    mode: Mode = "search",
) -> Piped:
    """One pass of SRCH-20 for the rows in `run_ids`. Never raises for a stage that fails: the
    failure is recorded and the pass ends, keeping whatever the earlier stages found."""
    out = Piped()
    surface = wera().surface
    with logfire.span("search pipeline", mode=mode) as span:
        try:
            _run(out, run_ids, now=now, caps=caps, cache=cache, mode=mode, surface_min=surface.min, surface_max=surface.max)
        except intake.Cancelled:
            raise
        except ApiError as exc:
            out.errors.append((exc.code, exc.message))
        finally:
            span.set_attributes(
                {
                    "tiers": out.tiers,
                    "serper_queries": out.queries,
                    "results": out.results,
                    "postings": out.kinds["posting"],
                    "listings_read": out.listings_read,
                    # SRCH-22 (21 Nov): the hunter's pages, renders, refusals and what they gave.
                    "hunt_pages": out.hunted.pages,
                    "hunt_listings": out.hunted.listings,
                    "hunt_followed": out.hunted.followed,
                    "hunt_rendered": out.hunted.rendered,
                    "hunt_credits": out.hunted.credits,
                    "hunt_refused": out.hunted.refused,
                    "hunt_skipped_refused": out.hunted.skipped,
                    "hunt_disallowed": out.hunted.disallowed,
                    "hunt_render_capped": out.hunted.render_capped,
                    "hunt_found": out.hunted.found,
                    "hunt_new": out.hunted.new,
                    "hunt_copies": out.hunted.copies,
                    "hunt_originals": out.hunted.originals,
                    "hunt_postings_by_page": out.hunted.by_page,
                    "read": out.read,
                    "accepted_by": dict(out.by_path),
                    "rejected": dict(out.rejected),
                    "firecrawl_credits": out.spend.credits_used,
                    "surfaced": out.surfaced,
                    "queued": out.queued,
                    "short": out.short or "",
                    "countries_dry": out.dry,
                    "sources_dry": out.sources_dry,
                    "previews_saved": out.previews_saved,
                    "previews_read": out.previews_read,
                    **{f"corpus_{k}": v for k, v in out.corpus.items()},
                }
            )
    return out


def _run(
    out: Piped,
    run_ids: dict[str, str],
    *,
    now: int,
    caps: SearchCaps,
    cache: "CrawlCache | None",
    mode: Mode,
    surface_min: int,
    surface_max: int,
) -> None:
    from ..services.store import Store

    bar = Bar(run_ids)
    # "Find more" first scores what is already saved and waiting — no network at all — and only
    # goes looking if that leaves it short.
    if mode == "more":
        judged = intake.judge([], now=now, run_ids=run_ids, progress_from=0.0, progress_to=0.5, limit=surface_max)
        out.surfaced += judged.surfaced
        out.errors += judged.errors
        if out.surfaced >= surface_min or _stops(judged.errors):
            return

    # 13 Dec (M35): corpus-first, when it is on for the account. Its matches in the shared corpus are
    # judged before the plan is even made; the job APIs, Serper and Firecrawl only top it up.
    if _corpus_first(out, run_ids, bar, now=now, surface_min=surface_min, surface_max=surface_max):
        if out.short:
            out.errors.append(("FEWER_THAN_8", f"Found {out.surfaced} of the {surface_min} a search aims for: {out.short}."))
        logfire.info("Search surfaced {surfaced} job(s) from the corpus alone", surfaced=out.surfaced, corpus=out.corpus)
        return

    # 21 Dec: Redis holds this search's queue, so it is checked before the Strategist plans (a model call)
    # rather than after: a Redis that won't take a write stops the search here, saying why.
    targets.connect()

    # Stage 1: the plan, and its queries.
    started = time.monotonic()
    # 3 Dec, timing only: planning's parts, for one line in the run's log. On 2 Dec planning was
    # 26 s and the Strategist's model call 2 s of it.
    planning: Counter[str] = Counter()
    with transaction() as session:
        store = Store(session, now)
        profile = store.get_profile()
        asking = len(strategist.target_countries(profile))
        planning["setup"] += _ms_since(started)
        step = time.monotonic()
        with bar.pacing(
            "planning",
            f"Planning searches for {_count(asking, 'country', 'countries')} with the Strategist",
            expected_s=store.plan_seconds(),
        ):
            planned, matrix = store.search_queries(refresh=True)
        planning["plan"] += _ms_since(step)
        step = time.monotonic()
        known = store.known_apply_urls()
        planning["links"] += _ms_since(step)
        key = store.plan_key()
        pool, reader = store.pool_key(), store.reader_key()
        # SRCH-26 (17 Nov): the pool is read best match first, scored against the CV for free.
        step = time.monotonic()
        cv = store.cv()
        rank = prefilter.lead_ranker(cv, profile.titles if profile else [], demo_mode=get_settings().wera_demo_mode)
        planning["ranker"] += _ms_since(step)
        credits_week = store.credits_this_week()
        week_cap = store.firecrawl_week_cap()  # 15 Dec (M47): the plan's
    if not planned:
        out.errors.append(("NO_QUERIES", "Add a target title to your search profile to search."))
        return

    # Redis and Serper are checked before anything is spent: a run that can't queue or can't ask
    # stops here, not after paying for half of it.
    client = targets.connect()
    queue = targets.TargetQueue(client, key, pool=pool, rank=rank, reader=reader)
    # SRCH-20 (21 Nov): what this search sends — each planned search's first phrasing and page this
    # pool hasn't asked in the last few days, in the plan's order. `planned` stays whole for the job
    # APIs, which ask by title and place, not by these words.
    memory = rotation.Asked(client, pool, now=now)
    turned = rotation.rotate(planned, memory.recall(), now=now)
    bar.done("planning", _plan_note(planned, matrix, now, turned), started)
    # 3 Dec, timing only, and no `ms`: the step above already counts planning's whole time.
    planning["other"] = max(_ms_since(started) - sum(planning.values()), 0)
    _timing_note(
        run_ids,
        "planning",
        bar.edges["planning"][1],
        f"Planning took {_secs(sum(planning.values()))}: the Strategist's plan {_secs(planning['plan'])} "
        f"(its model call and the robots.txt checks), {len(known)} saved links {_secs(planning['links'])}, "
        f"CV ranker {_secs(planning['ranker'])}, profile {_secs(planning['setup'])}, "
        f"queue and the rest {_secs(planning['other'])}",
    )
    meter = Guard(client, "serper")
    _allowance(run_ids, bar, meter, credits_week, week_cap)
    serper = Serper(max_queries=caps.max_serper_queries, guard=meter)
    queue.retire_others()
    boards = sites()
    tiers = sorted({q.tier for q in planned})
    # SRCH-31: the job APIs are "tier 0", asked before Serper — free, full text or a lead to find —
    # so Serper's first tier is only sent when they leave the search short of `surface.min`.
    person = feeds.recall_person(client, list(run_ids.values()))
    countries = {q.gl for q in planned if q.gl} or {c.lower() for c in (profile.countries if profile else [])}

    saved = {canonical_url(u) or u for u in known}

    def here(target: targets.Target) -> bool:
        """A pooled posting this search may read: found for a country now ticked (or for none), and
        not one the person already has — a shared pool outlives a CV, and a job already saved is
        not worth paying to read again."""
        if (canonical_url(target.url) or target.url) in saved:
            return False
        return not target.country or not countries or target.country in countries

    # SRCH-26: each ticked country's floor, then (23 Nov) each source's, then the best match. No ceilings.
    balance = targets.Balance(sorted(countries), per_run=surface_max)

    if any(feeds.skipped(f, countries=countries, person=person, profile=profile) is None for f in feeds.FEEDS):
        tiers = [0, *tiers]
    pending = [t for t in tiers if mode == "search" or t not in queue.tiers_sent()]
    # SRCH-32 (22 Nov): the search's one lookup allowance — the job APIs' snippet leads, the
    # aggregators' copies the tiers turn up, and the previews a short search reads — on one Serper
    # client of its own, made the first time anything needs a lookup.
    lookups = _Lookups(
        lambda: Serper(
            max_queries=wera().lookups_per_search,
            window=strategist.RESOURCE_WINDOW,
            guard=Guard(client, "serper"),
            lookups=True,  # 23 Nov: on into the day's reserve once the searches' share is spent
        ),
        wera().lookups_per_search,
    )
    # UPSK-06: the leads the title rule dropped, for Upskills once reading is done.
    near: list[strategist.NearMiss] = []
    # 23 Nov: this search's snippet leads kept as previews (no original found, or no lookup), by
    # link — the ones a source under its floor may make it up from, on their summary.
    kept: set[str] = set()

    # SRCH-26 (18 Nov): Firecrawl's search, asked instead when Serper's day is spent or it is
    # failing — never for the run's own cap, which is the person's limit, not a provider's.
    stand_in = FirecrawlSearch(max_queries=wera().source_share.firecrawl_searches, spend=out.spend, caps=caps)
    # SRCH-22 (21 Nov): one hunter for the search, so its caps, refusals and hunt cache span every
    # tier. Renders are charged to the run's credits; aggregators' originals take the search's lookups.
    hunter = hunt.Hunter(
        redis=client,
        run=run_ids.get("board_search") or next(iter(run_ids.values()), None),
        spend=out.spend,
        caps=caps,
        render=bool(get_settings().firecrawl_api_key),
        lookup=lookups.get,
        countries=sorted(countries),
    )

    def searcher() -> "Serper | FirecrawlSearch | None":
        if not serper.stopped:
            return serper
        if (
            serper.stopped in ("daily_budget", "account_share", "breaker")
            and not stand_in.stopped
            and get_settings().firecrawl_api_key
        ):
            return stand_in
        return None

    def sent() -> int:
        return serper.sent + stand_in.sent + lookups.sent

    def discover_next(only: set[str] | None = None) -> bool:
        """Stage 2 for the next tier. False when there is no tier left or Serper stopped.

        `only` (20 Nov): just the next tier's searches for these countries, which leaves the tier
        to send in full later — for a ticked country that ran dry under its floor."""
        if not pending or searcher() is None:
            return False
        if only is not None and pending[0] == 0:
            return False  # the job APIs are asked whole, at the start
        tier = pending[0] if only is not None else pending.pop(0)
        started = time.monotonic()
        if tier == 0:
            bar.at("apis", 0.0, "Asking the job APIs for your titles in each place")
            asked = strategist.discover_feeds(
                planned,
                profile,
                queue=queue,
                known_urls=known,
                sites=boards,
                now=now,
                redis=client,
                person=person,
                resource=lookups.get(),
                on_step=bar.step("apis"),
                rank=rank,
                # Two-thirds of the allowance at most, and only for good matches: the Google tiers'
                # copies and a short search's previews are still to come (22 Nov).
                lookups=strategist.api_lookups(lookups.total),
                bar=strategist.LOOKUP_BAR,
            )
            near.extend(asked.near_misses)
            queue.mark_tier_sent(0)
            # 21 Nov: the leads past the lookups, kept as previews — after the hard filters, with
            # no model call — for the person to read on demand, and for "Find more" to read.
            previewed = _save_previews(asked.previews, run_ids, now=now)
            kept.update(canonical_url(p.lead.url) or p.lead.url for p in asked.previews)
            out.previews_saved += previewed
            bar.done("apis", _feeds_note(asked, previewed), started)
            out.feeds = asked.by_feed
            out.leads = {
                "unique": asked.unique,
                "passed": asked.passed,
                "queued": asked.queued,
                "not_looked_for": asked.not_looked_for,
                "previews": previewed,
            }
            out.leads |= {f"dropped_{why}": n for why, n in asked.dropped.items()}
            out.queries = sent()
            out.errors += [("SEARCH", message) for message in asked.errors if ("SEARCH", message) not in out.errors]
            return True
        # The rotated plan: what this search asks (`rotation.rotate`). A search whose every phrasing
        # was asked lately is resting, so a tier can be shorter than planned, or empty.
        plan = turned.plan if tier != 4 else strategist.page_two_worth_asking(turned.plan, queue.postings_by_query())
        if only is not None:
            plan = [q for q in plan if q.gl in only]
        sending = sum(1 for q in plan if q.tier == tier)
        if not sending:
            if only is not None:
                return False
            # No page 1 was rich enough for its page 2, or every search in the tier was asked
            # lately (rotation): nothing to pay for.
            queue.mark_tier_sent(tier)
            return discover_next()
        engine = searcher()
        if engine is stand_in:
            room = max(stand_in.max_queries - stand_in.sent, 0)
            said = f"Searching with Firecrawl (Serper is resting): tier {tier}, up to {_count(min(sending, room), 'search', 'searches')}"
        else:
            room = max(serper.max_queries - serper.sent, 0)
            said = (
                f"Searching Google: tier {tier}, {_count(sending, 'search', 'searches')}"
                if sending <= room
                else f"Searching Google: tier {tier}, {room} of its {sending} searches (this run's limit is {serper.max_queries})"
            )
        bar.at("searching", 0.0, said, done=0, total=min(sending, room))
        found = strategist.discover(
            plan,
            [tier],
            serper=engine,  # type: ignore[arg-type]
            queue=queue,
            known_urls=known,
            sites=boards,
            profile=profile,
            on_step=bar.step("searching"),
            engine="firecrawl" if engine is stand_in else "google",
            hunter=hunter,
            on_asked=memory.note,
        )
        if only is None:
            queue.mark_tier_sent(tier)
        # 22 Nov: aggregators' copies the lookups didn't reach, kept to read when asked.
        previewed = _save_previews(found.previews, run_ids, now=now)
        kept.update(canonical_url(p.lead.url) or p.lead.url for p in found.previews)
        out.previews_saved += previewed
        note = _search_note(tier, found, "Firecrawl" if engine is stand_in else "Google", only, previewed)
        bar.done("searching", note + _google_left(meter), started)
        out.tiers.append(tier)
        out.queries = sent()
        out.results += found.results
        out.kinds.update(found.kinds)
        out.listings_read += found.listings_read
        out.hunted.add(found.hunted)
        out.errors += [("SEARCH", message) for message in found.errors if ("SEARCH", message) not in out.errors]
        return True

    if mode == "search":
        discover_next()  # a search always searches; "Find more" reads the queue first

    reading_started = time.monotonic()

    def reading(target: targets.Target) -> None:
        bar.at(
            "reading",
            out.surfaced / surface_max,
            f"Reading {target.title or 'a posting'} on {target.host} · {out.surfaced} of {surface_max} found so far",
            done=out.surfaced,
            total=surface_max,
        )

    # 20 Nov: postings are read a few at once (`harvest.READERS`), so the browser lives on a thread
    # of its own that every reader hands its pages to.
    topped_up = False
    read_previews = False
    floors_on_summary = False
    tried: set[str] = set()
    # 3 Dec, timing only: where reading's time goes, added up over its rounds for two lines in the
    # run's log — `read_*` from each harvest round, `judge_*` from each round's judging, and the
    # Google tiers and preview reads sent from inside the loop.
    took: Counter[str] = Counter()
    rounds = 0

    def searched(only: set[str] | None = None) -> bool:
        step = time.monotonic()
        try:
            return discover_next(only)
        finally:
            took["search"] += _ms_since(step)

    with harvest.browser_lane() as fetch_html:
        while out.surfaced < surface_max:
            with transaction() as session:
                intake._check_cancelled(session, list(run_ids.values()))
            batch = queue.take(min(harvest.BATCH, surface_max - out.surfaced), accept=here, balance=balance)
            if not batch and not floors_on_summary and 0 not in pending:
                # 23 Nov: nothing readable left (and the job APIs asked). A snippet source still
                # under its floor makes it up from its Good leads that found no original (or got no
                # lookup), on their summary.
                floors_on_summary = True
                step = time.monotonic()
                errors = _floors_on_summary(
                    out,
                    run_ids,
                    balance,
                    kept=kept,
                    tried=tried,
                    room=surface_max - out.surfaced,
                    countries=sorted(countries),
                    now=now,
                    profile=profile,
                    boards=boards,
                    caps=caps,
                    at=bar.edges["reading"][0] + (bar.edges["reading"][1] - bar.edges["reading"][0]) * out.surfaced / surface_max,
                )
                took["previews"] += _ms_since(step)
                # Nothing is left in the queue: a source still under its floor ran dry.
                balance.dry_sources |= set(balance.under_floor())
                if errors is not None:
                    if _stops(errors):
                        code = next(c for c, _ in errors if c in intake.STOPS_THE_RUN or c == "DAILY_CAP")
                        out.short = None if out.surfaced >= surface_min else _code_reason(code)
                        break
                    continue
            if not batch:
                if out.surfaced >= surface_min:
                    # 20 Nov: with no share by site, one full-text API can fill a search from one
                    # country, and the run stopped with the US and Canada at 0 and 1 of their 6.
                    # A ticked country that ran dry under its floor gets the next tier's searches
                    # for it, once, before the search ends.
                    dry = {c for c, _got, _floor in balance.short()}
                    if mode == "search" and dry and not topped_up and searched(only=dry):
                        topped_up = True
                        continue
                    break
                if searched():
                    continue
                # 22 Nov: nothing left to read or send, and short of `surface.min` — a search or
                # "Find more" alike reads its best previews in full, best match first, until it has
                # 8 or its budgets end, and scores them like any posting it read (21 Nov this was
                # "Find more" only, once every tier was sent).
                if not read_previews:
                    read_previews = True
                    step = time.monotonic()
                    errors = _read_short(
                        out,
                        run_ids,
                        lookups=lookups,
                        tried=tried,
                        surface_min=surface_min,
                        surface_max=surface_max,
                        boards=boards,
                        profile=profile,
                        caps=caps,
                        now=now,
                        cache=cache,
                        fetch_html=fetch_html,
                        redis=client,
                        countries=sorted(countries),
                        at=bar.edges["reading"][0]
                        + (bar.edges["reading"][1] - bar.edges["reading"][0]) * out.surfaced / surface_max,
                    )
                    took["previews"] += _ms_since(step)
                    if errors is not None:
                        out.queries = sent()
                        if _stops(errors):
                            code = next(c for c, _ in errors if c in intake.STOPS_THE_RUN or c == "DAILY_CAP")
                            out.short = None if out.surfaced >= surface_min else _code_reason(code)
                            break
                        continue
                out.short = _why_short(serper, pending, out.spend)
                break

            # Stage 3: read and check.
            lo, hi = bar.edges["reading"]
            progress = lo + (hi - lo) * out.surfaced / surface_max
            read = harvest.harvest(
                batch,
                caps=caps,
                spend=out.spend,
                now=now,
                sites=boards,
                queue=queue,
                cache=cache,
                fetch_html=fetch_html,
                parse=intake.normalise_with_model,
                redis=client,
                on_read=reading,
            )
            rounds += 1
            took.update({f"read_{k}": v for k, v in read.took.items()})
            out.read += len(batch) - read.put_back
            out.by_path.update(read.by_path)
            out.rejected.update(read.rejected)
            if read.put_back and not read.jobs:
                # A Firecrawl cap stopped paying, and nothing else in the round could be read for
                # free. The rest of the queue would go the same way.
                out.short = None if out.surfaced >= surface_min else _paid_cap(out.spend, caps)
                break
            if not read.jobs:
                continue

            # Stage 4: filter and score what passed, and nothing else.
            step = time.monotonic()
            judged = intake.judge(
                read.jobs,
                now=now,
                run_ids=run_ids,
                progress_from=progress,
                progress_to=min(hi, progress + (hi - lo) * len(read.jobs) / surface_max),
                limit=surface_max - out.surfaced,
                only_these=True,
            )
            took["judge"] += _ms_since(step)
            took.update({f"judge_{k}": v for k, v in judged.took.items()})
            out.surfaced += judged.surfaced
            # New and on the shortlist: a job saved hidden is new to the database, not to the person.
            out.new_ids |= judged.visible_new
            out.under_bar += judged.under_bar
            out.unscored += judged.unscored
            out.errors += judged.errors
            if _stops(judged.errors):
                code = next(c for c, _ in judged.errors if c in intake.STOPS_THE_RUN or c == "DAILY_CAP")
                out.short = None if out.surfaced >= surface_min else _code_reason(code)
                break

    # 22 Nov: the hunted links still queued are the ones this search didn't read: each becomes a
    # preview now, and leaves this person's queue, so it is one or the other and never both.
    out.previews_saved += _hunted_to_previews(
        queue, here, rank=rank, boards=boards, run_ids=run_ids, now=now, at=bar.edges["reading"][1]
    )
    out.queries = sent()
    out.queued = queue.size(accept=here)
    out.dry = [f"{c} {got} of {floor}" for c, got, floor in balance.short()]
    out.sources_dry = [f"{s} {got} of {floor}" for s, got, floor in balance.short_sources()]
    if rounds:
        _reading_timing(run_ids, bar.edges["reading"][1], took, rounds=rounds, read=out.read, total=_ms_since(reading_started))
    if out.read or out.surfaced:
        bar.done("reading", _reading_note(out, balance.split()), reading_started)
    if not _stops(out.errors):
        _near_misses(out, run_ids, near, cv=cv, rank=rank, now=now, at=bar.edges["reading"][1], redis=client)
    if out.short:
        out.errors.append(("FEWER_THAN_8", f"Found {out.surfaced} of the {surface_min} a search aims for: {out.short}."))
    logfire.info(
        "Search surfaced {surfaced} job(s), {queued} more queued",
        surfaced=out.surfaced,
        queued=out.queued,
        short=out.short or "",
        feeds=out.feeds,
    )


def _corpus_first(out: Piped, run_ids: dict[str, str], bar: Bar, *, now: int, surface_min: int, surface_max: int) -> bool:
    """13 Dec (M35): the account's matches in the shared corpus, judged as a search's first tier
    (`match.corpus_first`). Returns True when the search needs nothing more — `surface_min` found, or
    something that stops every search (the day's scoring limit, a refused key) — so nothing else is
    asked or paid for; False when it is off for the account or left the search short."""
    from ..match import corpus_first
    from ..services.store import Store

    with transaction() as session:
        if not corpus_first.enabled(session):
            return False
        store = Store(session, now)
        profile = store.get_profile()
        cv = store.cv()
    if profile is None or not profile.titles:
        return False  # nothing to match by: the plan says so (NO_QUERIES)
    started = time.monotonic()
    lo, hi = bar.edges["apis"]
    bar.at("apis", 0.0, "Looking through the postings WERA already holds for your titles and places")
    rank = prefilter.lead_ranker(cv, profile.titles, demo_mode=get_settings().wera_demo_mode)
    with transaction() as session:
        found = corpus_first.collect(session, profile, now, rank=rank)
    read_ms = _ms_since(started)
    judged: intake.Judged | None = None
    room = max(surface_max - out.surfaced, 0)
    if found.jobs and room:
        bar.at("apis", 0.2, f"Checking {_count(len(found.jobs), 'posting')} from the corpus against your profile")
        judged = intake.judge(
            found.jobs,
            now=now,
            run_ids=run_ids,
            progress_from=lo + (hi - lo) * 0.2,
            progress_to=hi,
            limit=room,
            only_these=True,
            keep_hidden=False,
            posting_ids=found.posting_ids,
        )
        out.surfaced += judged.surfaced
        out.new_ids |= judged.visible_new
        out.under_bar += judged.under_bar
        out.unscored += judged.unscored
        out.errors += judged.errors
    enough = out.surfaced >= surface_min
    stops = judged is not None and _stops(judged.errors)
    if stops and not enough:
        code = next(c for c, _ in judged.errors if c in intake.STOPS_THE_RUN or c == "DAILY_CAP")  # type: ignore[union-attr]
        out.short = _code_reason(code)
    out.corpus = {
        "read": found.read,
        "matched": found.matched,
        "known": found.known,
        "judged": len(found.jobs) if judged is not None else 0,
        "surfaced": judged.surfaced if judged is not None else 0,
        "read_ms": read_ms,
        "took_ms": _ms_since(started),
    }
    bar.done("apis", _corpus_note(found, judged, enough=enough, stops=stops, surface_min=surface_min, read_ms=read_ms), started)
    return enough or stops


def _corpus_note(
    found: "corpus_first.Found", judged: "intake.Judged | None", *, enough: bool, stops: bool, surface_min: int, read_ms: int
) -> str:
    """The corpus step's line in the run's log: what it read and found, and what the search does next."""
    head = f"The corpus: {_count(found.read, 'posting')} read in {_secs(read_ms)}"
    if not found.matched:
        return f"{head}, none for your titles and places; asking the job APIs and Google"
    mine = f", {found.matched} for your titles and places" + (f" ({found.known} already yours)" if found.known else "")
    if judged is None:
        return f"{head}{mine}, none new; asking the job APIs and Google"
    said = f"{head}{mine}; {len(found.jobs)} checked, {judged.surfaced} on your list"
    if enough:
        return f"{said} — enough, so no job API, Google search or Firecrawl was asked"
    if stops:
        return f"{said}, and the search stopped there"
    return f"{said} — short of {surface_min}, so the job APIs and Google top it up"


def _near_misses(
    out: Piped,
    run_ids: dict[str, str],
    near: list["strategist.NearMiss"],
    *,
    cv: object,
    rank: object,
    now: int,
    at: float,
    redis: object | None = None,
) -> None:
    """UPSK-06 (20 Nov): the jobs this CV nearly matched, read for what they ask, once the search's
    own jobs are scored. A failure here costs Upskills some near misses and never the search.

    **In the background on a real install** (20 Nov): read inside the run, it held a search open
    31–40 s after its last job was scored, and held "Find more" 32 s to read three — time the person
    spent waiting on Upskills, which nothing on the Jobs screen needs. `capture` opens its own units
    of work, so it runs on its own thread once the search's jobs are in, and says what it read in
    the logs rather than the run's step log (the run has finished by then). SQLite and the demo
    keep it in line, in order, where the tests and the one writer need it.

    UPSK-08 (22 Nov): then the Upskills analyst, on the same thread once its reads are done — one
    fast-tier call at most, for the gap terms not labelled yet (`upskills_analyst.after_search`,
    which never raises). Not in the demo, which has no gaps worth a label.
    """
    from ..services import near_misses, upskills_analyst

    cfg = wera().upskills
    if cfg.near_miss_per_search <= 0 and cfg.analyst_terms <= 0:
        return
    if db_engine().dialect.name != "sqlite" and not get_settings().wera_demo_mode:

        def later() -> None:
            if cfg.near_miss_per_search > 0:
                try:
                    got = near_misses.capture(near, cv=cv, rank=rank, now=now, redis=redis)  # type: ignore[arg-type]
                except Exception:  # noqa: BLE001 — Upskills' extra evidence, never anything a search waits on
                    logfire.exception("Near misses for Upskills failed")
                else:
                    logfire.info(
                        "Upskills: {extracted} near misses read for what they ask ({above} close to the CV of {candidates})",
                        extracted=got.extracted,
                        above=got.above_floor,
                        candidates=got.candidates,
                        seconds=got.seconds,
                    )
            upskills_analyst.after_search(cv, now=now)

        threading.Thread(target=contextvars.copy_context().run, args=(later,), name="near-misses", daemon=True).start()
        return
    _near_misses_inline(out, run_ids, near, cv=cv, rank=rank, now=now, at=at, redis=redis)
    if not get_settings().wera_demo_mode:
        upskills_analyst.after_search(cv, now=now)


def _near_misses_inline(
    out: Piped,
    run_ids: dict[str, str],
    near: list["strategist.NearMiss"],
    *,
    cv: object,
    rank: object,
    now: int,
    at: float,
    redis: object | None = None,
) -> None:
    """UPSK-06 in line with the run, on SQLite and in the demo, with its step in the run's log."""
    from ..services import near_misses

    if wera().upskills.near_miss_per_search <= 0:
        return
    started = time.monotonic()
    intake.report(run_ids, phase="harvesting", progress=at, detail="Reading the jobs you nearly matched, for Upskills")
    try:
        got = near_misses.capture(near, cv=cv, rank=rank, now=now, redis=redis)  # type: ignore[arg-type]
    except Exception:  # noqa: BLE001 — Upskills' extra evidence, never a reason a search fails
        logfire.exception("Near misses for Upskills failed")
        return
    out.near_misses = got
    if got.candidates:
        message = (
            f"Upskills: {got.extracted} of the jobs you nearly matched read for what they ask "
            f"({got.above_floor} close to your CV of {got.candidates}, {got.already_read} read before)"
        )
        intake.report(
            run_ids,
            phase="harvesting",
            progress=at,
            detail=message,
            note=message,
            took_ms=int((time.monotonic() - started) * 1000),
        )


class _Lookups:
    """A search's one lookup allowance (SRCH-32, 22 Nov): a Serper client of its own with
    `lookups_per_search` searches, made the first time something needs a lookup — most searches'
    copies and previews need none, and a client that is never asked shouldn't exist."""

    def __init__(self, make: "Callable[[], Serper]", total: int) -> None:
        self._make, self.total = make, total
        self.client: Serper | None = None

    def get(self) -> Serper:
        if self.client is None:
            self.client = self._make()
        return self.client

    @property
    def sent(self) -> int:
        return self.client.sent if self.client is not None else 0

    def left(self) -> int:
        """Lookups this search can still send: none once the client stopped (its cap, the day's
        share, the breaker). A lookup answered from Redis costs nothing, so this is the least left."""
        if self.total <= 0:
            return 0
        client = self.get()
        return 0 if client.stopped else max(client.max_queries - client.sent, 0)


def _save_previews(found: list["strategist.Preview"], run_ids: dict[str, str], *, now: int) -> int:
    """The job APIs' leads past the lookups, saved as previews (21 Nov): built as jobs
    (`normalise.from_lead`), through the hard filters, ranked by their `lead_ranker` score, and
    never shown to a model. Returns how many are new. A failure here costs the previews, never the
    search. An aggregator's copy (22 Nov) is saved the same way, with the site it is a copy on."""
    from ..services.store import Store
    from ..sources import normalise

    if not found:
        return 0
    try:
        jobs = [normalise.from_lead(p.lead, p.feed, p.country, now, match=p.score, found_on=p.found_on) for p in found]
        # In the pass's turn (3 Dec, `intake.saving`): the feeds save beside the board search now.
        with intake.saving(), transaction() as session:
            return Store(session, now).save_previews(jobs, run_ids=run_ids)
    except intake.Cancelled:
        raise
    except Exception:  # noqa: BLE001 — previews are extra, never a reason a search fails
        logfire.exception("Couldn't save the search's previews")
        return 0


def _hunted_to_previews(
    queue: targets.TargetQueue,
    here: "Callable[[targets.Target], bool]",
    *,
    rank: "targets.Ranker | None",
    boards: list,
    run_ids: dict[str, str],
    now: int,
    at: float = 1.0,
) -> int:
    """22 Nov: the hunted links this search queued and didn't read, taken off this person's queue
    and saved as previews (`normalise.from_hunted`): keyed by their own address, ranked by the
    queue's ranker on their link text, through the hard filters, with no model call — a short
    search, or the person, reads one where it is with no lookup. A link for a country no longer
    ticked stays pooled for it. Returns how many previews are new."""
    from ..services.store import Store
    from ..sources import normalise

    left = queue.take(1_000_000, accept=lambda t: t.listing is not None and here(t))
    if not left:
        return 0
    try:
        scores = rank([(t.title, t.snippet) for t in left]) if rank is not None else [None] * len(left)
        jobs = []
        for target, score in zip(left, scores, strict=True):
            title, employer = hunt.employer_of(target.url, target.title)
            jobs.append(
                normalise.from_hunted(
                    target.url,
                    title=title or target.title,
                    employer=employer,
                    site=hunt.site_name(target.listing or target.url, boards),
                    listing=target.listing,
                    now=now,
                    match=score,
                )
            )
        with intake.saving(), transaction() as session:  # in the pass's turn (3 Dec)
            saved = Store(session, now).save_previews(jobs, run_ids=run_ids)
    except intake.Cancelled:
        raise
    except Exception:  # noqa: BLE001 — previews are extra; the links are put back rather than lost
        logfire.exception("Couldn't save the hunted links as previews")
        queue.put_back(left)
        return 0
    if saved:
        message = f"{_count(saved, 'link')} the hunter found and this search didn't read saved as previews"
        intake.report(run_ids, phase="harvesting", progress=at, detail=message, note=message)
    logfire.info("Hunted links saved as previews: {saved} new of {left}", saved=saved, left=len(left))
    return saved


def _read_short(
    out: Piped,
    run_ids: dict[str, str],
    *,
    lookups: _Lookups,
    tried: set[str],
    surface_min: int,
    surface_max: int,
    boards: list,
    profile: object,
    caps: SearchCaps,
    now: int,
    cache: "CrawlCache | None",
    fetch_html: object,
    redis: object,
    at: float,
    countries: "list[str] | None" = None,
) -> list[tuple[str, str]] | None:
    """A search short of `surface_min` with nothing left to read or send (22 Nov): its best
    previews read in full, `PREVIEW_ROUND` at a time, until it has `surface_min` or a budget ends —
    `PREVIEW_READS` a search, the lookups left (a hunted link needs none; a job API's lead or an
    aggregator's copy needs one), the day's scoring limit (MATCH-05, `intake.judge`), the Firecrawl
    caps. Scored like the postings a search reads, fit bar included. Returns the scoring's errors,
    or None when there was nothing to read.

    **Each ticked country's floor first** (SRCH-32, 22 Nov): the previews are read in
    `targets.floors_first`'s order — each country's floor of `PREVIEW_READS`, from its previews at
    the lookup bar or above, then the rest best match first — so the lookups they take are shared
    out by country too. Best match first alone read British previews only, with 28 Swiss ones
    waiting.

    **Each source's floor too** (SRCH-26, 23 Nov): within that order, each source with previews
    (Google, each job API — `_preview_source`) gets its floor of `PREVIEW_READS`
    (`targets.source_floor`) from its Good ones first; the rest best match first, no ceilings.

    **Out of lookups, a good match within its source's floor is scored on its summary** (SRCH-26,
    MATCH-04, 22–23 Nov): a job API's lead or a copy at `LOOKUP_BAR` (Good) or better that can't
    get a lookup, and whose source hasn't yet had its floor of this search's preview reads, is
    scored rough on its summary, capped, rather than waiting for the person; a weaker one, or one
    past its source's floor, waits. The tracked link is never requested either way."""
    from ..services.store import Store
    from ..sources import previews

    with transaction() as session:
        waiting = [p for p in Store(session, now).list_previews() if p.id not in tried]

    def good(p: object) -> bool:
        match = getattr(p, "preview_match", None)
        return match is None or match >= strategist.LOOKUP_BAR

    ticked = list(countries or [])
    if ticked:
        # A preview for a place no longer ticked waits for it: the filters would only hide it.
        waiting = [p for p in waiting if not p.location.country or p.location.country.lower() in ticked]
    # 23 Nov (SRCH-32): a search's own reads never take a preview outside the person's places — the
    # location rule would only hide it once read, spending a lookup. The person reads those themselves
    # ("Read the full ad", "Read the best N"), where the location rule gives way.
    waiting = [p for p in waiting if not p.outside_places]
    ordered: list = []
    for group in (waiting,):
        order = targets.floors_first(
            group, PREVIEW_READS, ticked, lambda p: p.location.country, floor_ok=good, limit=len(group), source=_preview_source
        )
        ordered += [group[i] for i in order]
    waiting = ordered
    # 23 Nov: each source's floor of the reads, as `floors_first` ordered them — and the only Good
    # leads scored on their summary when no lookup is left (one past its source's floor waits).
    floor = targets.source_floor(PREVIEW_READS, len({_preview_source(p) for p in waiting}))
    by_source: Counter = Counter()
    read = originals = summary = unread = 0
    added = under = unscored = 0
    errors: list[tuple[str, str]] = []
    while waiting and out.surfaced < surface_min and read < PREVIEW_READS:
        with transaction() as session:
            intake._check_cancelled(session, list(run_ids.values()))
            allowance = Store(session, now).score_allowance()
            cap_message = Store(session, now).score_cap_message() if allowance == 0 else ""
        if allowance == 0:
            # Nothing read that can't be scored: the lookups and the reads keep for the person.
            errors.append(("DAILY_CAP", cap_message))
            out.errors.append(("DAILY_CAP", cap_message))
            break
        room = min(PREVIEW_ROUND, PREVIEW_READS - read, allowance if allowance is not None else PREVIEW_ROUND)
        left = None  # asked only when a preview needs a lookup
        pick: list = []
        on_summary: set[str] = set()
        for preview in waiting:
            if len(pick) >= room:
                break
            source = _preview_source(preview)
            if previews.is_direct(preview):
                pick.append(preview)
                by_source[source] += 1
                continue
            if preview.title and preview.company:
                left = lookups.left() if left is None else left
                if left > 0:
                    pick.append(preview)
                    by_source[source] += 1
                    left -= 1
                    continue
            if good(preview) and preview.preview_match is not None and by_source[source] < floor:
                # Good or better, within its source's floor, and no lookup for it: scored on its
                # summary (MATCH-04). One past its source's floor waits for the person.
                pick.append(preview)
                on_summary.add(preview.id)
                by_source[source] += 1
        if not pick:
            break  # what is left needs lookups this search hasn't got, and is under Good or past its floor: it waits
        chosen = {p.id for p in pick}
        tried |= chosen
        waiting = [p for p in waiting if p.id not in chosen]
        looking = any(not previews.is_direct(p) and p.id not in on_summary for p in pick)
        got = previews.read_many(
            pick,
            serper=lookups.get() if looking else None,
            sites=boards,
            profile=profile,  # type: ignore[arg-type]
            caps=caps,
            spend=out.spend,
            now=now,
            cache=cache,
            fetch_html=fetch_html,  # type: ignore[arg-type]
            parse=intake.normalise_with_model,
            redis=redis,
            lookups_at_once=strategist.LOOKUPS_AT_ONCE,
            no_lookup=on_summary,
        )
        read += len(pick)
        summary += len(on_summary)
        originals += got.originals
        unread += len(got.unread)
        if not got.jobs:
            continue
        judged = intake.judge(
            got.jobs, now=now, run_ids=run_ids, progress_from=at, progress_to=at, limit=len(got.jobs), only_these=True
        )
        out.surfaced += judged.surfaced
        out.new_ids |= judged.visible_new
        out.under_bar += judged.under_bar
        out.unscored += judged.unscored
        added += len(judged.visible_new)
        under += judged.under_bar
        unscored += judged.unscored
        out.errors += judged.errors
        errors += judged.errors
        if _stops(judged.errors):
            break
    if not read:
        return errors or None
    out.read += read
    out.by_path["preview"] += read - unread
    out.previews_read += read
    full = read - summary
    did = [f"read {_count(full, 'preview')} in full ({originals} had their original)" if full else ""]
    did.append(f"{summary} scored on their summary (no lookups left)" if summary else "")
    did.append(f"{unread} couldn't be read" if unread else "")
    message = f"{_added_note(added, under, unscored)} · short of {surface_min}: {', '.join(d for d in did if d)}"
    intake.report(run_ids, phase="harvesting", progress=at, detail=message, note=message)
    return errors


def _snippet_lead(preview: object) -> bool:
    """A preview that is a snippet: a snippet API's lead (Adzuna, Careerjet, Jooble) or an
    aggregator's copy — never a full-text API's posting, and never a hunted link, whose "summary"
    is only its link's text."""
    from ..sources import previews

    if previews.is_direct(preview):  # type: ignore[arg-type]
        return False
    via = getattr(preview, "via", None)
    if via:
        return via in feeds.FEEDS and not feeds.FEEDS[via].full_text
    found_on = getattr(preview, "found_on", None)
    return found_on is not None and found_on.kind == "copy"


def _floors_on_summary(
    out: Piped,
    run_ids: dict[str, str],
    balance: targets.Balance,
    *,
    kept: set[str],
    tried: set[str],
    room: int,
    countries: list[str],
    now: int,
    profile: object,
    boards: list,
    caps: SearchCaps,
    at: float,
) -> list[tuple[str, str]] | None:
    """A snippet source under its floor with nothing readable left (SRCH-26, MATCH-04, 23 Nov),
    in every search: its best leads at `LOOKUP_BAR` (Good) or better that this search found and
    kept as previews (`kept`, by link: looked for with no original found, or no lookup) are scored rough-only on their summary
    (capped), up to its floor, through `intake.judge`, so the fit bar and the day's scoring limit
    apply. Each leaves the previews like any preview read: found by this search, counted as added.
    Nothing is fetched — no lookup, and never the tracked link. Returns the scoring's errors, or None
    when there was nothing to score.

    On 23 Nov (wera_eval, finance CV) Adzuna's lookups found an original for one lead of its
    several Good ones, the rest became previews, and Adzuna ended 1 of its floor of 2."""
    from ..services.store import Store
    from ..sources import previews

    if room <= 0 or not kept or balance.source_floor <= 0:
        return None
    with transaction() as session:
        waiting = [
            p
            for p in Store(session, now).list_previews()
            if p.id not in tried
            and (canonical_url(p.apply_url) or p.apply_url) in kept
            and _snippet_lead(p)
            and p.preview_match is not None
            and p.preview_match >= strategist.LOOKUP_BAR
            and (not p.location.country or not countries or p.location.country.lower() in countries)
        ]
    # 23 Nov (SRCH-32): never a preview outside the person's places — the location rule would hide it
    # once scored; the person reads those themselves.
    waiting = [p for p in waiting if not p.outside_places]
    if not waiting:
        return None
    # A snippet source with Good leads waiting has leads in this search: it joins the floors.
    balance.sources |= {_preview_source(p) for p in waiting}
    short = balance.under_floor()
    pick: list = []
    for preview in waiting:  # best match first
        source = _preview_source(preview)
        if short.get(source, 0) > 0 and len(pick) < room:
            pick.append(preview)
            short[source] -= 1
    if not pick:
        return None
    with transaction() as session:
        intake._check_cancelled(session, list(run_ids.values()))
        allowance = Store(session, now).score_allowance()
        cap_message = Store(session, now).score_cap_message() if allowance == 0 else ""
    if allowance == 0:
        out.errors.append(("DAILY_CAP", cap_message))
        return [("DAILY_CAP", cap_message)]
    if allowance is not None:
        pick = pick[:allowance]
    tried |= {p.id for p in pick}
    got = previews.read_many(
        pick,
        serper=None,  # no lookup: each is scored on its summary
        sites=boards,
        profile=profile,  # type: ignore[arg-type]
        caps=caps,
        spend=out.spend,
        now=now,
        no_lookup={p.id for p in pick},
    )
    for preview in pick:
        balance.note_summary(_preview_source(preview), (preview.location.country or "").lower() or None)
    out.read += len(pick)
    out.by_path["preview"] += len(pick)
    out.previews_read += len(pick)
    if not got.jobs:
        return []
    judged = intake.judge(got.jobs, now=now, run_ids=run_ids, progress_from=at, progress_to=at, limit=room, only_these=True)
    out.surfaced += judged.surfaced
    out.new_ids |= judged.visible_new
    out.under_bar += judged.under_bar
    out.unscored += judged.unscored
    out.errors += judged.errors
    each = Counter(_preview_source(p) for p in pick)
    said = ", ".join(f"{s} {n}" for s, n in each.most_common())
    message = (
        f"{_added_note(len(judged.visible_new), judged.under_bar, judged.unscored)} · "
        f"{_count(len(pick), 'lead')} scored on their summary to make up a source's floor ({said})"
    )
    intake.report(run_ids, phase="harvesting", progress=at, detail=message, note=message)
    return judged.errors


def _preview_source(preview: object) -> str:
    """A preview's source, as `targets.source_of` names a posting's: the job API it came from, else
    "google" (an aggregator's copy a Google tier found, or a hunted link)."""
    return getattr(preview, "via", None) or "google"


def _stops(errors: list[tuple[str, str]]) -> bool:
    return any(code in intake.STOPS_THE_RUN or code == "DAILY_CAP" for code, _ in errors)


def _code_reason(code: str) -> str:
    if code == "DAILY_CAP":
        return "the scoring limit of the last 24 hours is used up"
    if code == "BUDGET_REACHED":
        return "this week's model budget is spent"
    return "the model provider stopped answering"


def _why_short(serper: Serper, pending: list[int], spend: SearchOutcome) -> str:
    """Which limit ended a search below `surface.min`, in the words the run row shows."""
    if serper.stopped == "cap":
        return f"the limit of {serper.max_queries} searches a run was reached"
    if serper.stopped == "breaker":
        return "Serper was rate-limiting or failing, so WERA is leaving it alone for a minute — try again shortly"
    if serper.stopped == "daily_budget":
        return "today's Google searches are spent — the rest of the day is kept for lookups"
    if serper.stopped == "account_share":
        return "your share of today's Google searches is used — the rest is kept for scheduled searches and lookups"
    if serper.stopped == "plan_month":
        # 15 Dec (M47): the plan's month, not handed to Firecrawl (`searcher`): the job APIs and the corpus still searched.
        return "your plan's Google searches for this month are used — the job APIs and saved postings were still searched"
    if serper.stopped:
        return "Serper refused the key"
    if spend.capped:
        return _paid_cap(spend, None)
    if not pending:
        return "every search in the plan has been sent — there were no more postings to read"
    return "the searches found no more postings"


def _paid_cap(spend: SearchOutcome, caps: SearchCaps | None) -> str:
    """Which Firecrawl limit stopped paying: the paid reads a run may make, or its credits."""
    if spend.capped == "pages":
        limit = f" of {caps.max_pages}" if caps is not None else ""
        return f"the limit{limit} paid page reads a run may make was reached"
    return "this run's Firecrawl credits are spent"


def _count(n: int, noun: str, plural: str | None = None) -> str:
    return f"{n} {noun if n == 1 else plural or noun + 's'}"


def _ms_since(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _secs(ms: int) -> str:
    return f"{ms / 1000:.1f} s"


def _timing_note(run_ids: dict[str, str], phase: str, progress: float, message: str) -> None:
    """A line in the run's log saying where a step's time went (3 Dec, timing only). No `ms`: the
    step's own line already counts its whole time, and `steps_of` would count it twice."""
    intake.report(run_ids, phase=phase, progress=progress, stage=1.0, detail=message, note=message)


def _reading_timing(run_ids: dict[str, str], progress: float, took: Counter, *, rounds: int, read: int, total: int) -> None:
    """Reading's time, added up over its rounds, as three lines (3 Dec, timing only): what the
    wall clock went on, then the readers' and the judging's own parts."""
    parts = ("read_wall", "judge", "search", "previews")
    rest = max(total - sum(took[k] for k in parts), 0)
    _timing_note(
        run_ids,
        "harvesting",
        progress,
        f"Reading took {_secs(total)} over {_count(rounds, 'round')}: reading {_count(read, 'posting')} "
        f"{_secs(took['read_wall'])}, judging {_secs(took['judge'])}, Google tiers {_secs(took['search'])}, "
        f"previews {_secs(took['previews'])}, the rest {_secs(rest)}",
    )
    _timing_note(
        run_ids,
        "harvesting",
        progress,
        f"Reading's parts, summed over up to {harvest.READERS} readers: pages {_secs(took['read_page'])}, "
        f"browser {_secs(took['read_render'])}, model {_secs(took['read_parse'])}, Firecrawl "
        f"{_secs(took['read_firecrawl'])}, robots.txt {_secs(took['read_gate'])}, job APIs {_secs(took['read_api'])}",
    )
    _timing_note(
        run_ids,
        "harvesting",
        progress,
        f"Judging's parts: filters {_secs(took['judge_rules'])}, saving {_secs(took['judge_save'])}, waiting list "
        f"{_secs(took['judge_pool'])}, scoring {_secs(took['judge_scoring'])}, fit bar and analytics "
        f"{_secs(took['judge_after'])}, CV and profile {_secs(took['judge_setup'])}, commit {_secs(took['judge_prefilter'])}",
    )


def _plan_note(planned: list, matrix: object | None, now: int, turned: "rotation.Rotated | None" = None) -> str:
    """What planning came to, for the run's log — and, since 21 Nov, how much of it is new to ask."""
    from ..clock import iso

    countries = _count(len({q.gl for q in planned if q.gl}), "country", "countries")
    searches = _count(len(planned), "search", "searches")
    if matrix is None:
        text = f"The Strategist didn't answer, so the searches use your titles as written: {searches} in {countries}"
    elif getattr(matrix, "generated_at", None) == iso(now):
        text = f"The Strategist planned {searches} in {countries}"
    else:
        text = f"Today's plan still fits your CV and profile: {searches} in {countries}"
    return text + (_rotation_note(turned) if turned is not None else "")


def _rotation_note(turned: "rotation.Rotated") -> str:
    """SRCH-20 (21 Nov): how this search's queries differ from the plan's own words, which a
    search a day earlier may already have sent. Nothing to say when it asks the plan as written."""
    parts = [
        f"{turned.rephrased} in other words" if turned.rephrased else "",
        f"{turned.deeper} at a later page" if turned.deeper else "",
        f"{turned.rested} asked lately, resting" if turned.rested else "",
    ]
    said = [p for p in parts if p]
    return f" · {', '.join(said)}" if said else ""


def _allowance(run_ids: dict[str, str], bar: Bar, meter: Guard, credits_week: int, week: int | None = None) -> None:
    """H4 (21 Nov): what is left of the providers' allowances as the search starts, as a line in
    its log — the Serper day every run and person shares (`guard.daily`, the share a search may
    use, and since 23 Nov the lookups' reserve past it), and the week's Firecrawl credits
    (`max_credits_per_week`). Said before anything is spent, so a short search can be read against
    what it had."""
    week = wera().max_credits_per_week if week is None else week  # 15 Dec (M47): the plan's, when given
    parts = [f"Firecrawl credits left this week: {max(week - credits_week, 0)} of {week}"]
    if (left_of := meter.left_today()) is not None:
        google = f"Google searches left today: {left_of[0]} of {left_of[1]}"
        # 23 Nov: and the lookups' reserve, the part of the Serper day searches leave for them.
        if (reserve := meter.lookups_left_today()) is not None:
            google += f" · lookups left: {reserve[0]} of {reserve[1]}"
        parts.insert(0, google)
    message = " · ".join(parts)
    intake.report(run_ids, phase="planning", progress=bar.edges["planning"][1], stage=1.0, detail=message, note=message)


def _google_left(meter: Guard) -> str:
    """The Serper day left after a tier, for its note: " · 88 of 120 Google searches left today"."""
    left_of = meter.left_today()
    return f" · {left_of[0]} of {left_of[1]} Google searches left today" if left_of else ""


def _feeds_note(asked: "strategist.FeedDiscovery", previewed: int = 0) -> str:
    used = {f: st for f, st in asked.by_feed.items() if "skipped" not in st}
    searches = sum(int(st.get("searches", 0)) for st in used.values())  # type: ignore[call-overload]
    leads = sum(int(st.get("leads", 0)) for st in used.values())  # type: ignore[call-overload]
    # 22 Nov: a feed with no search (Arbeitnow) says what it matched of what it read instead.
    each = ", ".join(
        f"{feeds.FEEDS[f].name} {st['leads']:,} matched of {st['read']:,} read"
        if "read" in st
        else f"{feeds.FEEDS[f].name} {st['searches']}"
        for f, st in used.items()
        if st.get("searches")
    )
    # 22 Nov: and why, in a few words: "Himalayas (its terms aren't reviewed yet)".
    left = [f"{feeds.FEEDS[f].name} ({_short(str(st['skipped']))})" for f, st in asked.by_feed.items() if st.get("skipped")]
    # 22 Nov: links and reads, not jobs — "683 postings, 35 queued" was read as jobs found.
    text = f"Job APIs: {_count(searches, 'search', 'searches')}, {_count(leads, 'link')} to postings, {asked.queued} to read"
    if each:
        text += f" ({each})"
    if asked.unique:
        text += f" · {asked.passed} of {asked.unique} passed your filters"
    if previewed:
        # 21 Nov: the leads past the lookups, kept to show and read on demand.
        text += f" · {previewed} saved as previews"
    if left:
        text += f" · not asked: {', '.join(left)}"
    return text


def _short(why: str) -> str:
    """A skip reason without its pointer to the file that sets it."""
    return re.sub(r"\s*\([^()]*config/wera\.yaml\)$", "", why)


def _search_note(
    tier: int, found: "strategist.Discovery", engine: str = "Google", only: set[str] | None = None, previewed: int = 0
) -> str:
    postings = found.kinds["posting"]
    where = f" for {', '.join(sorted(c.upper() for c in only))}" if only else ""
    text = (
        f"{engine}, tier {tier}{where}: {_count(found.asked, 'search', 'searches')}, "
        f"{_count(found.results, 'result')}, {_count(postings, 'link')} to postings, {found.queued} to read"
    )
    skipped = [
        part
        for part in (
            f"{found.excluded} left out by title" if found.excluded else "",
            f"{found.known} already saved" if found.known else "",
        )
        if part
    ]
    text += (f" ({', '.join(skipped)})" if skipped else "") + _hunt_note(found.hunted)
    if previewed:
        text += f" · {_count(previewed, 'copy', 'copies')} saved as previews"
    return text


def _hunt_note(hunted: hunt.Hunted) -> str:
    """SRCH-22 (21 Nov): what hunting the pass's pages of jobs came to, after the search's own
    counts — "Hunted 12 pages (3 rendered): 85 links to postings, 41 not seen before", and the
    pages it left alone, which say why a page gave nothing. Empty when the pass had no page to hunt."""
    if not (hunted.listings or hunted.refused or hunted.skipped or hunted.disallowed or hunted.originals):
        return ""
    text = (
        f" · Hunted {_count(hunted.pages, 'page')} ({hunted.rendered} rendered): "
        f"{_count(hunted.found, 'link')} to postings, {hunted.new} not seen before"
    )
    left = hunted.refused + hunted.skipped
    alone = [
        part
        for part in (
            f"{left} refused" if left else "",
            f"{hunted.disallowed} barred by robots.txt" if hunted.disallowed else "",
            f"{_count(hunted.originals, 'original')} behind aggregators" if hunted.originals else "",
        )
        if part
    ]
    return text + (f" ({', '.join(alone)})" if alone else "")


def _added_note(added: int, under: int, unscored: int) -> str:
    """What reached the person, first in a reading step's log line (22 Nov): "9 added to your list
    (2 not scored yet), 1 under your bar". The step's other numbers are links and reads, and were
    read as jobs — "35 queued to read", then 1 on the list."""
    text = f"{added} added to your list"
    if unscored:
        text += f" ({unscored} not scored yet)"
    return text + (f", {under} under your bar" if under else "")


def _reading_note(out: Piped, split: str = "") -> str:
    """What reading came to, short enough for the log's 200 characters: what reached the list first
    (22 Nov), then the reads, split by place and source (SRCH-26), and what they came to. How each
    was read is in Logfire."""
    refused = sum(out.rejected.values())
    where = f" ({split})" if split else ""
    text = f"{_added_note(len(out.new_ids), out.under_bar, out.unscored)} · read {_count(out.read, 'posting')}{where}"
    text += f": {sum(out.by_path.values())} readable"
    if refused:
        top = out.rejected.most_common(1)[0][0].replace("-", " ")
        text += f", {refused} refused (most: {top})"
    return text

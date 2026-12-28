"""One intake run: find jobs, judge them, rank them (SRCH-08, SCH-02, SCH-04, UX-01).

The shape of the run matters more than any single step:

1. **Each channel is fetched on its own** and writes its own `intake_runs` row, so one channel
   failing never takes the others with it (SCH-04). A board that's down costs that board.
2. **Everything is collapsed together** before anything is scored, so a job found three ways is
   scored once (NORM-05/06, T-06).
3. **The cheap rules run before the expensive ones**: hard filters, then the embedding
   pre-filter, then the model. By the time a model is asked, the list is short.
4. **The previous list survives a failure.** Jobs are only written once the run has something
   to write, so a failed run leaves yesterday's shortlist exactly as it was (SCH-04).

Cancellation is checked between steps (UX-01): a person who changes their mind shouldn't have
to wait for a model call they no longer want.
"""

import contextvars
import functools
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import logfire

from ..analytics_events import capture
from ..clock import iso, now_ms, parse_ms
from ..config import (
    Organisation,
    companies_file,
    organisations,
    organisations_file,
    senders,
    wera,
)
from ..db.session import engine, transaction
from ..domain import dedupe, filters
from ..errors import ApiError
from ..llm.gateway import AUTH, BUDGET, KEY_LIMIT, MESSAGES, QUOTA, RATE
from ..nodes import fit, prefilter
from ..schemas.jobs import Job
from ..schemas.llm_outputs import JobCardList
from ..schemas.profile import SearchProfile
from ..services import companies as watchlist
from ..services import company_import
from ..settings import get_settings
from ..sources import (
    ats_discovery,
    ats_feeds,
    crawl_cache,
    firecrawl_search,
    inbox,
    normalise,
    resolve,
)
from ..sources.extract import NOT_A_JOB
from ..sources.firecrawl_search import SearchCaps
from ..tenancy import carried

CHANNELS = ("board_search", "email_alert", "watchlist")

# Conditions that belong to the account rather than to the job in front of them: a rejected key,
# a key past its own spending limit, spent credit, a spent budget, a provider saying "slow down".
# Scoring stops at the first one.
STOPS_THE_RUN = frozenset({AUTH, KEY_LIMIT, QUOTA, BUDGET, RATE})


@dataclass
class ChannelOutcome:
    """What one channel produced, and what it cost."""

    channel: str
    jobs: list[Job] = field(default_factory=list)
    queries: int = 0
    results: int = 0
    credits_used: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)
    partial: bool = False
    last_uid: int | None = None
    # Messages read, for the inbox's line on the channel strip — distinct from `results`, which
    # counts the job cards those messages contained.
    emails: int = 0
    # The watchlist's own result, kept so closed-job detection can tell "gone from a feed that
    # answered" from "a feed that didn't answer" (ATS-03).
    feed: ats_feeds.FeedResult | None = None
    # SRCH-20: a channel that saved and scored its own jobs (the board search's pipeline). `run`
    # leaves its jobs out of the shared judging, and reads these instead.
    judged: bool = False
    new_ids: set[str] = field(default_factory=set)
    surfaced: int = 0
    queued: int = 0
    # Boards this run added to the watchlist (ATS-05).
    discovered: int = 0
    # SRCH-10: what the crawl cache answered for free, in Firecrawl's credit units.
    credits_saved: int = 0
    # SRCH-05: pages `sources.extract` read for nothing, against pages that still needed a paid
    # Firecrawl scrape.
    local_pages: int = 0
    fallback_pages: int = 0
    # 9 Dec (M34): the watchlist's read of the corpus in corpus mode (`match.run.Matched`): its jobs are
    # judged keeping only what is kept and the near misses, and its watermark moves once they are saved.
    corpus: Any = None


class Cancelled(Exception):
    """Raised between steps when the person cancelled the run (UX-01)."""


class Progress(Protocol):
    """How a channel says how far through itself it is, as a fraction of its own work.

    The channel doesn't know which slice of the bar it owns — `run` does, because only it knows
    how many channels there are — so a channel reports 0…1 of itself and the caller maps that
    onto the run's bar.

    `phase` and `detail` are the channel's to name: it is the only thing that knows whether it is
    searching or scraping, and which board it is doing it to.
    """

    def __call__(
        self,
        fraction: float,
        *,
        phase: str,
        detail: str | None = None,
        done: int,
        total: int,
        results: int,
        note: str | None = None,
        took_ms: int | None = None,
    ) -> None: ...


# ---------------------------------------------------------------------------
# Channels


def watch_titles(profile: SearchProfile) -> list[str]:
    """What the watchlist looks for: the file's own list, or the search profile's titles.

    Defaulting to the profile is what ties the watchlist to the CV — upload a new CV, approve
    the regenerated profile, and the boards WERA watches follow (CV-03, PRF-04).
    """
    configured = [t for t in companies_file().watch_titles if t.strip()]
    return configured or [t for t in profile.titles if t.strip()]


def discovery_due(last_run: str | None, now: int) -> bool:
    """ATS-05: weekly by default, and immediately on an install that has never run it."""
    every = companies_file().discover_every_days
    if every <= 0 or get_settings().wera_demo_mode:
        return False  # DEMO-02: the demo never searches
    if not last_run:
        return True
    try:
        return now - parse_ms(last_run) >= every * 24 * 60 * 60 * 1000
    except (ValueError, TypeError):
        return True


def run_discovery(profile: SearchProfile, now: int) -> tuple[ats_discovery.DiscoveryOutcome, int]:
    """Searches for boards hiring for the watch titles, and adds what it confirms to the shared
    watchlist (ATS-05). The search is paid once for every account, since its clock is the platform's.

    The pass also adds this account's own watch on each board it found, and tags the untagged
    companies with an industry in one batch. A tagging failure costs the tags, never the boards.
    """
    cfg, file = wera(), companies_file()
    titles = watch_titles(profile)
    if not titles:
        return ats_discovery.DiscoveryOutcome(), 0
    today = watchlist.today_of(now)

    with transaction() as session:
        known = watchlist.enabled_boards(session)
    found, outcome = ats_discovery.discover(
        titles,
        profile.locations,
        known,
        max_queries=cfg.discovery_max_queries,
        credits_per_search=firecrawl_search.SEARCH_CREDITS,
        today=today,
    )
    with transaction() as session:
        watchlist.upsert_found(session, found, titles=titles, countries=profile.countries, today=today)
        watchlist.add_watches(session, found, cap=file.max_companies, source=watchlist.SOURCE_DISCOVERY, today=today)
    # 3 Dec: and the boards saved jobs link to. A Teamtailor or Workable job found by a Google search
    # names its board in the apply link; confirming it here (free feed fetches, at most
    # `JOB_URL_LIMIT` a pass) puts it on the daily watchlist without a paid search for it.
    try:
        company_import.adopt_saved(today=today, redis=ats_feeds.shared_redis())
    except Exception as exc:  # noqa: BLE001 — the searched boards are kept even when these aren't
        logfire.exception("Adopting boards from saved jobs failed")
        outcome.errors.append(f"Couldn't add boards from saved jobs ({type(exc).__name__}).")
    # Its own transaction: the model call is slow, and must not hold the boards' write open.
    try:
        with transaction() as session:
            watchlist.classify_pending(session)
    except Exception as exc:  # noqa: BLE001 — the boards are kept even when the tags aren't
        logfire.exception("Industry tagging failed")
        outcome.errors.append(f"Couldn't tag companies by industry ({type(exc).__name__}).")
    return outcome, len(found)


def from_watchlist(profile: SearchProfile, now: int, *, discover: bool = False, tick: Progress | None = None) -> ChannelOutcome:
    """ATS-01: the employers' own boards, and ATS-05: finding which boards those are."""
    out = ChannelOutcome(channel="watchlist")
    if discover:
        if tick is not None:
            tick(0.0, phase="discovering", detail="looking for employers hiring your titles", done=0, total=0, results=0)
        try:
            found, _total = run_discovery(profile, now)
            out.queries = found.queries
            out.credits_used = found.credits_used
            out.discovered = len(found.found)
            out.errors += [("BOARD_DISCOVERY", message) for message in found.errors]
        except Exception as exc:  # noqa: BLE001 — discovery failing must not cost the watchlist
            logfire.exception("Board discovery failed")
            out.errors.append(("BOARD_DISCOVERY", f"Couldn't search for new boards ({type(exc).__name__})."))

    # This account's watches: its hand-pinned boards from companies.yaml, and the discovered boards
    # that fit its titles. Both are idempotent, so this runs on every pass.
    file = companies_file()
    with transaction() as session:
        today = watchlist.today_of(now)
        watchlist.import_seed(session, file.companies, today=today)
        watchlist.adopt(session, watch_titles(profile), cap=file.max_companies, today=today)
        watched = watchlist.watched(session)
        mode = matching_mode(session)
    orgs = organisations()
    if mode == "corpus":
        return _from_corpus(out, profile, now, orgs=orgs, tick=tick)
    if not watched and not orgs:
        return out
    if tick is not None:
        # One fetch per employer covers every job on that board, so this is the honest unit: a
        # watchlist of 32 companies is 32 requests, not 3,913 jobs.
        tick(
            0.3,
            phase="feeds",
            detail=f"{len(watched)} {'employer' if len(watched) == 1 else 'employers'}",
            done=0,
            total=len(watched),
            results=0,
        )
    started = time.monotonic()
    asked = {"at": started}

    def employer(done: int, total: int, said: str) -> None:
        if tick is not None:
            tick(0.3 + 0.3 * done / max(total, 1), phase="feeds", detail=said, done=done, total=total, results=0)
        # 14 Dec: a cancelled run stops reading boards, rather than reading the rest for nobody. Asked
        # every few seconds, not every board: each ask is a round trip to the database.
        runs = getattr(tick, "run_ids", None)
        if runs and time.monotonic() - asked["at"] >= CANCEL_CHECK_SECONDS:
            asked["at"] = time.monotonic()
            with transaction() as session:
                _check_cancelled(session, runs)

    # 14 Dec: details (SmartRecruiters, BambooHR, Polymer) only for the postings the filters would keep —
    # the same `hidden_reason` the run applies afterwards — and then the near misses, whose text Upskills
    # reads. Every other posting is hidden for its title, place or age, none of which a detail changes.
    def wanted(feed: ats_feeds.FeedJob) -> int:
        reason = filters.hidden_reason(normalise.from_feed(feed, now), profile, now)
        return 2 if reason is None else 1 if reason.startswith(filters.NEAR_MISS) else 0

    result = ats_feeds.fetch_all(watched, on_read=employer, wanted=wanted)
    # ATS-05: each board's health, from this fetch. A board that didn't answer is retired only after
    # `retire_after_failures` of them in a row, and a hand-made board never is.
    with transaction() as session:
        watchlist.record_feed(
            session,
            watched,
            answered=result.answered,
            job_counts=Counter(f"{job.ats.vendor}:{job.ats.board_token}" for job in result.jobs),
            skipped=result.skipped,
        )
        retired = watchlist.retire_after(session, file.retire_after_failures)
    if retired:
        logfire.info("Retired {count} board(s) after repeated failures: {boards}", count=len(retired), boards=", ".join(retired))
    if tick is not None and watched:
        missed = len(watched) - len(result.answered)
        tick(
            0.6,
            phase="feeds",
            detail=None,
            done=len(watched),
            total=len(watched),
            results=len(result.jobs),
            note=f"Employer feeds: {len(watched)} read, {len(result.jobs)} open jobs"
            + (f", {missed} didn't answer" if missed else ""),
            took_ms=int((time.monotonic() - started) * 1000),
        )
    if orgs:
        _from_organisations(orgs, profile, now, into=result, tick=tick)
    out.errors += [("WATCHLIST_FEED", message) for message in result.errors]
    out.results = len(result.jobs)
    out.jobs = [normalise.from_feed(feed, now) for feed in result.jobs]
    out.feed = result
    if mode == "shadow":
        _shadow(profile, now, out.jobs)
    return out


def matching_mode(session: Any) -> str:
    """The account's matcher mode (9 Dec, M34): `legacy`, `shadow` or `corpus` (`match.run.mode_for`)."""
    from ..match import run as matching

    return matching.mode_for(session)


def _from_corpus(
    out: ChannelOutcome, profile: SearchProfile, now: int, *, orgs: list[Organisation], tick: Progress | None = None
) -> ChannelOutcome:
    """The watchlist in corpus mode (9 Dec, M34): the account's matches read from the shared postings past
    its watermark (`match.run.collect`) instead of a fetch of every board it watches. The crawler reads
    the boards, for everyone, and keeps their health (`companies.record_check`), so this fetches nothing
    from them. The international organisations aren't in the corpus, so they are read as before.

    The jobs are judged by the shared pass with `keep_hidden=False` and their `posting_id`s, and the
    watermark moves only once they are saved (`_judge_and_finish`)."""
    from ..match import run as matching

    started = time.monotonic()
    if tick is not None:
        tick(0.3, phase="feeds", detail="Matching the shared postings against your titles and places", done=0, total=0, results=0)
    with transaction() as session:
        matched = matching.collect(session, profile, now)
    if tick is not None:
        tick(
            0.6,
            phase="feeds",
            detail=None,
            done=0,
            total=0,
            results=len(matched.jobs),
            note=f"Shared postings: {matched.read} new since your last match, {len(matched.jobs)} matching your titles and places",
            took_ms=int((time.monotonic() - started) * 1000),
        )
    result = ats_feeds.FeedResult()
    if orgs:
        _from_organisations(orgs, profile, now, into=result, tick=tick)
    out.errors += [("WATCHLIST_FEED", message) for message in result.errors]
    out.jobs = [*matched.jobs, *(normalise.from_feed(feed, now) for feed in result.jobs)]
    out.results = len(out.jobs)
    # The organisations' lists only: ATS-03 closes what left a list that answered, and the corpus closes
    # the boards' postings itself (`match.run.closed_job_ids`).
    out.feed = result
    out.corpus = matched
    return out


def _shadow(profile: SearchProfile, now: int, jobs: list[Job]) -> None:
    """Shadow mode (9 Dec, M34): what the matcher would have found beside what this fetch found, logged
    and kept for `wera match status`. Nothing the matcher found is saved, and its failing costs nothing."""
    from ..match import compare

    try:
        compare.shadow(profile, now, jobs)
    except Exception:  # noqa: BLE001 — a comparison never costs the watchlist
        logfire.exception("The matcher's shadow comparison failed")


def _from_organisations(
    orgs: list[Organisation], profile: SearchProfile, now: int, *, into: ats_feeds.FeedResult, tick: Progress | None = None
) -> None:
    """SRCH-34: international organisations' own vacancy systems, read into the watchlist's result.

    A posting is read in full only if its list entry passes the profile's filters (MATCH-01) —
    the same `hidden_reason` the run applies afterwards, so nothing is read that would be hidden.
    Their ids all go into `listed`, so ATS-03 closes only what left a list that answered.
    """
    from ..sources import organisations as org_feeds

    started = time.monotonic()
    if tick is not None:
        names = ", ".join(o.name for o in orgs[:3]) + ("…" if len(orgs) > 3 else "")
        tick(0.6, phase="feeds", detail=f"Reading the vacancy lists of {names}", done=0, total=len(orgs), results=len(into.jobs))

    def wanted(feed: ats_feeds.FeedJob) -> bool:
        return filters.hidden_reason(normalise.from_feed(feed, now), profile, now) is None

    def step(fraction: float, said: str) -> None:
        if tick is not None:
            tick(0.6 + 0.35 * fraction, phase="feeds", detail=said, done=0, total=0, results=len(into.jobs))

    # Which of the postings that pass are read in full: the best matches to the CV (17 Nov).
    from ..services.store import Store

    try:
        with transaction() as session:
            cv = Store(session, now).cv()
        rank = prefilter.lead_ranker(cv, profile.titles, demo_mode=get_settings().wera_demo_mode)
    except Exception:  # noqa: BLE001 — without a CV to rank by, the newest are read first, as before
        rank = None
    found = org_feeds.fetch_all(orgs, wanted=wanted, max_details=organisations_file().max_details, on_step=step, rank=rank)
    if tick is not None:
        tick(
            0.95,
            phase="feeds",
            detail=None,
            done=len(orgs),
            total=len(orgs),
            results=len(into.jobs) + len(found.jobs),
            note=f"International organisations: {len(found.listed)} listed, {len(found.jobs)} matching read in full"
            + (f", {len(found.errors)} not read" if found.errors else ""),
            took_ms=int((time.monotonic() - started) * 1000),
        )
    into.jobs += found.jobs
    into.errors += found.errors
    into.answered |= found.answered
    into.listed |= found.listed


def sites_due(last_run: str | None, now: int) -> bool:
    """SRCH-12: weekly by default, and on the first board search an install ever runs.

    Mirrors `discovery_due` exactly, including the demo guard — and for the same reason it is
    weekly rather than per-run: the constraint is the person who has to review a proposal, not
    the four credits. A queue nobody clears is indistinguishable from a broken feature.
    """
    from ..config import sites_file

    every = sites_file().discover_every_days
    if every <= 0 or get_settings().wera_demo_mode:
        return False  # DEMO-02: the demo never searches
    if not last_run:
        return True
    try:
        return now - parse_ms(last_run) >= every * 24 * 60 * 60 * 1000
    except (ValueError, TypeError):
        return True


def run_site_discovery(profile: SearchProfile, now: int) -> tuple[int, int, list[tuple[str, str]]]:
    """Propose new boards and write them unreviewed. Returns (proposed, credits, errors).

    Rides the board-search channel rather than the watchlist, because it spends Firecrawl
    credits and the whole point of the scheduler's shape is that credit spend happens when a
    person clicks (see `api/scheduler.py`). It also means they are present to see the proposal.
    """
    from ..config import sites_file, write_sites
    from ..sources import site_discovery

    file = sites_file()
    merged, outcome = site_discovery.discover(profile, file, today=datetime.fromtimestamp(now / 1000, tz=UTC).date())
    if outcome.found:
        # Append-only, so this can never cost someone a board they chose.
        write_sites(merged)
    return len(outcome.found), outcome.credits_used, [("SITE_DISCOVERY", m) for m in outcome.errors]


def normalise_with_model(text: str) -> dict[str, Any] | None:
    """`extract`'s last free rung: the fast tier reads a page no parser could (SRCH-05).

    About $0.0002 a page against 5 Firecrawl credits (~$0.019). The task was already written —
    its prompt, schema and config row all existed with **no call site** — so this is a wiring
    change, not a new model call.

    Its own short transaction, because the scrape loop runs outside one on purpose: the budget
    check and the `llm_calls` row both need a session, and holding one open across thirty page
    reads would lock SQLite for the whole crawl.
    """
    from ..llm.gateway import structured
    from ..llm.prompts import untrusted
    from ..schemas.llm_outputs import NormalisedJob

    try:
        with transaction() as session:
            out = structured(session, "job.normalise", NormalisedJob, {"job": untrusted("job page", text)}, context={})
        if not out.is_job_posting:
            return {NOT_A_JOB: True}  # read and understood: stop here, pay nothing more for it
        return out.model_dump(by_alias=True)
    except ApiError:
        # A spent budget or a refused key is a reason to fall through to Firecrawl, not to fail
        # the page. `structured` has already recorded what it cost.
        return None


def from_board_search(
    profile: SearchProfile,
    known_urls: set[str],
    caps: SearchCaps,
    now: int,
    cache: "crawl_cache.CrawlCache | None" = None,
    tick: Progress | None = None,
    discover: bool = False,
    run_ids: dict[str, str] | None = None,
) -> ChannelOutcome:
    """Board search: the search pipeline (SRCH-20, `graphs.search_pipeline`), which plans,
    discovers, harvests and scores, stopping at 8–12 jobs (SRCH-26).

    The jobs come back already saved and scored, so `jobs` is empty and `judged` is set: `run`
    mustn't judge them a second time. SRCH-12's weekly look for new boards still rides here first,
    because it is the one part of a board search that still uses Firecrawl search.
    """
    from . import search_pipeline

    out = ChannelOutcome(channel="board_search", judged=True)

    if discover:
        if tick is not None:
            tick(0.0, phase="discovering", detail="looking for new job boards", done=0, total=0, results=0)
        try:
            found, credits, errors = run_site_discovery(profile, now)
            out.discovered = found
            out.credits_used += credits
            out.errors += errors
        except Exception as exc:  # noqa: BLE001 — looking for boards must not cost the search
            logfire.exception("Site discovery failed")
            out.errors.append(("SITE_DISCOVERY", f"Couldn't look for new boards ({type(exc).__name__})."))

    piped = search_pipeline.run(run_ids or {}, now=now, caps=caps, cache=cache)
    out.queries = piped.queries
    out.results = piped.results
    out.credits_used += piped.spend.credits_used
    out.credits_saved = piped.spend.credits_saved
    out.local_pages = piped.spend.local_pages
    out.fallback_pages = piped.spend.fallback_pages
    out.partial = piped.partial
    out.errors += piped.errors
    out.new_ids = piped.new_ids
    out.surfaced = piped.surfaced
    out.queued = piped.queued
    return out


# 15 Dec (M44): the messages the scheduler's inbox job already read from the shared mailbox and routed to
# this account by their plus-tag (`services.inbox_routing`). Set around `run` by the scheduler; when it is,
# `from_inbox` reads these instead of the mailbox. `to_thread` and the side thread copy it along.
PREFETCHED: contextvars.ContextVar[list[tuple[int, bytes]] | None] = contextvars.ContextVar("inbox_prefetched", default=None)


def from_inbox(
    session: Any, profile: SearchProfile, last_uid: int | None, now: int, tick: Progress | None = None
) -> ChannelOutcome:
    """MAIL-01…10: read the alerts folder, then resolve what it found.

    15 Dec (M44): from the messages the scheduler routed here (`PREFETCHED`) when there are some; else
    from the mailbox, keeping only this account's plus-tagged mail unless the mailbox is the `local`
    account's alone (`inbox_routing.single_mailbox`)."""
    from ..services import inbox_routing

    out = ChannelOutcome(channel="email_alert")
    env = get_settings()
    prefetched = PREFETCHED.get()
    password = env.alerts_imap_app_password.get_secret_value() if env.alerts_imap_app_password else ""
    if prefetched is None and not (env.alerts_imap_host and env.alerts_imap_user and password):
        out.errors.append(("INBOX_NOT_CONFIGURED", "Set the inbox details to use the alert channel."))
        return out
    if tick is not None:
        # The mailbox, not the account: `alerts_folder` is what a person configured, and naming it
        # is how they can tell "read the wrong folder" from "no new alerts".
        tick(0.2, phase="reading", detail=env.alerts_folder, done=0, total=0, results=0)

    def extract(text: str) -> list[dict[str, Any]]:
        """MAIL-04's fallback, on the fast tier, with no tools and no URLs in the prompt."""
        from ..llm.gateway import structured
        from ..llm.prompts import untrusted

        reply = structured(
            session,
            "email.extract",
            JobCardList,
            {"email": untrusted("job alert email", text)},
            context={},
        )
        return [c.model_dump(by_alias=True) for c in reply.cards]

    if prefetched is not None:
        # The scheduler's own read: the platform's last UID moved past these, and this account's own
        # (its "Check now") is left where it was.
        result = inbox.read_all(prefetched, senders(), extract=extract)
        result.checked = len(prefetched)
    else:
        only_tag = None if inbox_routing.single_mailbox() else inbox_routing.tag_for(session)
        result = inbox.check(
            host=str(env.alerts_imap_host),
            user=str(env.alerts_imap_user),
            password=password,
            folder=env.alerts_folder,
            senders=senders(),
            last_uid=last_uid,
            now=datetime.fromtimestamp(now / 1000, tz=UTC),
            extract=extract,
            only_tag=only_tag,
        )
    out.results = len(result.cards)
    out.emails = result.checked
    out.last_uid = result.last_uid
    out.errors = [("INBOX", message) for message in result.errors]
    if result.rejected_unauthenticated:
        logfire.info("{count} alert(s) failed sender authentication", count=result.rejected_unauthenticated)

    for meta, card in result.cards:
        found = resolve.resolve(title=card.title, company=card.company, url=card.url or card.linkedin_url)
        job = normalise.from_card(
            title=card.title,
            company=card.company,
            location_raw=card.location_raw,
            url=found.url if found.ats else card.url,
            detail=f"{meta.sender}-alert",
            now=now,
        )
        if card.linkedin_url:
            job.linkedin_url = card.linkedin_url  # MAIL-07
        if found.ats is not None:
            job.ats = found.ats
            job.dedupe_key = dedupe.key_for(job)
            job.id = normalise.job_id(job.dedupe_key)
        out.jobs.append(job)
    return out


# ---------------------------------------------------------------------------
# The run


def _check_cancelled(session: Any, run_ids: list[str]) -> None:
    from ..db.models import IntakeRunRow

    for run_id in run_ids:
        row = session.get(IntakeRunRow, run_id)
        if row is not None and row.status == "cancelled":
            raise Cancelled


# How a run's 0–1 bar is divided. Scoring is the long phase — 40 jobs at roughly eleven seconds
# each — so fetching is deliberately given a small slice. A bar that sat at 0 for seven minutes
# and then jumped to 1 was the honest reading of the original code, which only ever animated
# `progress` in demo mode.
SEARCH_SHARE = 0.25
# How often, at most, the watchlist asks between boards whether its run was cancelled (14 Dec).
CANCEL_CHECK_SECONDS = 5.0

# How the board search's own slice divides between asking and reading. Fetching is *not* seconds
# — twenty queries and up to thirty page scrapes is minutes of wall clock — and reporting only
# between channels left the bar frozen at 2% for all of it, which is what "the loading bar
# doesn't work" meant. A scrape is slower than a search but there are fewer of them, so the two
# halves come out roughly even.
QUERY_SHARE = 0.6


# How long a `detail` may be, matching `intake_runs.detail`. A job title or a board domain fits;
# anything longer is truncated rather than refused, because a heartbeat must never be the thing
# that fails a run.
DETAIL_LIMIT = 200
# The finished steps a run keeps (`intake_runs.log`). A search is a dozen or so; the oldest go
# first, so a long one still shows how it ended.
LOG_LIMIT = 20


def report(
    run_ids: dict[str, str],
    *,
    phase: str,
    progress: float,
    detail: str | None = None,
    done: int | None = None,
    total: int | None = None,
    results: int | None = None,
    stage: float | None = None,
    note: str | None = None,
    took_ms: int | None = None,
) -> None:
    """Publish a progress heartbeat, in its own committed transaction.

    It has to commit. Scoring used to run inside one long write transaction, which meant the
    number was unreadable until the work it described had finished, and — on SQLite — that no
    other request could write for the duration either. Each heartbeat ends the transaction,
    which both publishes the figure and lets the API back in.

    `progress` is the whole run and never goes back: a channel that reports late used to pull a
    finished board search's bar from 97% to 25%. `stage` is how far through the current step,
    0–1, reset when the phase changes. `note` adds a finished step to the run's log (UX-01): what
    it did, in a sentence naming what it found, and `took_ms`, how long it took.

    A heartbeat is never worth failing a run over, so this swallows its own errors.
    """
    from ..db.models import IntakeRunRow

    try:
        with transaction() as session:
            for run_id in run_ids.values():
                row = session.get(IntakeRunRow, run_id)
                if row is not None and row.status == "running":
                    if stage is not None:
                        row.stage_progress = round(min(max(stage, 0.0), 1.0), 4)
                    elif phase != row.phase:
                        row.stage_progress = 0.0
                    row.phase, row.progress = phase, round(max(progress, row.progress or 0.0), 4)
                    # `detail` is cleared when not given, unlike the counters below. A phase has
                    # moved on by the time the next heartbeat lands, and a sentence left behind
                    # from the previous one is worse than no sentence: it says WERA is reading a
                    # board it finished with minutes ago.
                    row.detail = detail[:DETAIL_LIMIT] if detail else None
                    # Omitted means "leave it alone", not "zero". The between-channel heartbeat
                    # carries only a progress figure, and zeroing the counts there blanked the
                    # label — "20 / 20 queries" flicked back to "Searching boards…" on the step
                    # before scoring started.
                    if done is not None:
                        row.done = done
                    if total is not None:
                        row.total = total
                    if results is not None:
                        # So "found 12 so far" is readable while the crawl is still going. The
                        # final tally is written once at the end of the run either way.
                        row.results = results
                    if note:
                        step = {"at": iso(now_ms()), "phase": phase, "message": note[:DETAIL_LIMIT], "ms": took_ms}
                        row.log = [*(row.log or []), step][-LOG_LIMIT:]
    except Exception:  # noqa: BLE001 — telling someone how far along we are is not load-bearing
        logfire.warn("Could not record run progress")


@dataclass
class Judged:
    new_ids: set[str] = field(default_factory=set)
    scored: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)
    # Jobs left in the pool after this pass took its batches — what "Find more" starts from.
    pool: int = 0
    # Jobs this pass left on the list with a fit report — what SRCH-26 counts towards its 8–12.
    # Hidden jobs never count: not those the filters hid, nor those scored under the fit bar.
    surfaced: int = 0
    # The new jobs that made the shortlist rather than the hidden list: what a run calls "new".
    # A preview this pass read into a job is new to it too (22 Nov, `Store.upsert_jobs`).
    visible_new: set[str] = field(default_factory=set)
    # 22 Nov, for the run's log: scored and hidden under the fit bar, and new on the list with no
    # score yet (the day's scoring limit reached first).
    under_bar: int = 0
    unscored: int = 0
    # 23 Nov: hidden by the filters before any score (MATCH-01), for the bulk preview read's tally.
    hidden: int = 0
    # 3 Dec, timing only: ms by step — `setup` (CV, profile, settings), `rules` (the free filters),
    # `save` (`upsert_jobs`), `pool` (what waits for a score, and the day's allowance), `prefilter`
    # (the embedding ranking, and the commit), `scoring`, `after` (fit bar, and analytics outside a
    # pass), `waited` (the feeds' wait for the board search, only with something to score).
    took: Counter = field(default_factory=Counter)


@dataclass
class _Pass:
    """What one top-level pass — `run`, `rescore`, `find_more` — shares across its `judge` calls (3 Dec).

    A board search judges every harvest round, and the feeds judge once beside it, so one pass is
    many `judge` calls. Three things belong to the pass rather than to any one of them:

    * **`probed`**: a `fit.score` call has answered this pass. The one-job probe (a refused key or
      a spent budget is the same for every job, so it is learned from one call) is needed once a
      pass, not once a round: on 2 Dec every batch waited a whole score alone before the rest.
    * **`scored`**: something was scored, so `analytics.fit_totals` is refreshed once, as the pass
      ends (OBS-03). It was refreshed after every round, 7–9 s each, 45–55 s of a search.
    * **`saving`**: the feeds now save their jobs while the board search is still running (`run`),
      and `Store.upsert_jobs` reads what is saved and then inserts what isn't. Two at once could
      both find a job missing and save it twice, so a pass's saves take turns.
    * **`saved`**: what the pass has saved so far, by NORM-05's key, the apply link and employer.
      A job one channel found and another saved earlier in the pass is the same job (T-06): it is
      saved under the earlier one's id, so it is one row with both sources, new once. That used to
      come from merging every channel's finds before any were saved (`dedupe.collapse`), which the
      feeds' save beside the board search can no longer wait for.

    Outside a pass (`judge` called on its own, as the preview reads and the tests do) each call
    probes, refreshes and saves for itself, as before.
    """

    probed: bool = False
    scored: bool = False
    saving: Any = field(default_factory=threading.RLock)  # a `threading.RLock`
    saved_by_key: dict[str, Job] = field(default_factory=dict)
    # 20 Dec (Phase 2): near duplicates through `dedupe.NearIndex`, not a scan of the employer's jobs.
    saved_near: dedupe.NearIndex = field(default_factory=dedupe.NearIndex)

    def same_as_saved(self, jobs: list[Job]) -> list[Job]:
        """`jobs`, each one this pass already saved under another id given that id (`saved`, 3 Dec).

        `dedupe.collapse`'s two rules — the same key, or a near duplicate (NORM-06) — plus the same
        apply link, which a board's copy and the employer's own feed share under different keys.
        Called inside `saving`, so nothing is saved between the look and the save."""
        out: list[Job] = []
        for job in jobs:
            prior = next((self.saved_by_key[k] for k in _keys_of(job) if k in self.saved_by_key), None)
            if prior is None:
                prior = self.saved_near.find(job)
            out.append(job if prior is None or prior.id == job.id else job.model_copy(update={"id": prior.id}))
        return out

    def remember(self, saved: list[Job]) -> None:
        """What a save stored (`Store.upsert_jobs`' jobs, under the ids they were stored as)."""
        for job in saved:
            for key in _keys_of(job):
                self.saved_by_key.setdefault(key, job)
            self.saved_near.add(job)


def _keys_of(job: Job) -> list[str]:
    """A job's NORM-05 keys: its own, the one its fields make now, and its apply link's."""
    canonical = dedupe.canonical_url(job.apply_url)
    keys = [job.dedupe_key, dedupe.key_for(job), f"url:{canonical}" if canonical else ""]
    return list(dict.fromkeys(k for k in keys if k))


_PASS: contextvars.ContextVar[_Pass | None] = contextvars.ContextVar("intake_pass", default=None)


@contextmanager
def _one_pass() -> Iterator[_Pass]:
    """The pass `judge` calls inside this block share (`_Pass`); a nested one joins the outer one.

    Threads started with this context (the feeds' side pass, `carried` scoring) join it too: they
    copy the context, and the `_Pass` in it is the same object."""
    current = _PASS.get()
    if current is not None:
        yield current
        return
    this = _Pass()
    token = _PASS.set(this)
    try:
        yield this
    finally:
        _PASS.reset(token)
        if this.scored:
            from ..services import analytics

            # OBS-03, once a pass (3 Dec): the new totals, for anyone reading `analytics`. In a
            # `finally`, so scores committed before a cancellation or a failure still reach it.
            analytics.refresh_quietly()


def _as_one_pass[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """`fn` as one pass (`_one_pass`): `run`, `rescore` and `find_more` are each one (3 Dec)."""

    @functools.wraps(fn)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
        from ..services.plans import provider_caps

        # 15 Dec (M47): and the account's Serper queries count against its plan's month, scheduled or not.
        with _one_pass(), provider_caps():
            return fn(*args, **kwargs)

    return wrapped


def saving() -> AbstractContextManager[object]:
    """Held while a pass saves jobs (`_Pass.saving`, 3 Dec), committed inside it. Nothing outside a pass."""
    current = _PASS.get()
    return current.saving if current is not None else nullcontext()


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _s(ms: int) -> str:
    return f"{ms / 1000:.1f} s"


# 20 Dec (Phase 2 review): channels a pass fetches again each time. A hidden job from any other (an alert
# email, read once; a job the person pasted) is kept, or a widened profile could never bring it back.
_REFETCHED = frozenset({"watchlist", "board_search"})


def _keeps_hidden(job: Job, posting_ids: Mapping[str, int] | None) -> bool:
    """With `keep_hidden=False` (9 Dec, M34): whether a hidden job is still saved — a near miss, a job seen
    on a channel that isn't fetched again, or a job no corpus posting stands behind (when `posting_ids`
    says which do)."""
    from ..match.run import is_near_miss

    if is_near_miss(job):
        return True
    if any(source.channel not in _REFETCHED for source in job.sources):
        return True
    return posting_ids is not None and job.id not in posting_ids and job.dedupe_key not in posting_ids


def judge(
    jobs: list[Job],
    *,
    now: int,
    run_ids: dict[str, str] | None = None,
    progress_from: float = SEARCH_SHARE,
    progress_to: float = 1.0,
    limit: int | None = None,
    only_these: bool = False,
    scope: str = "board",
    asked: bool = False,
    log_steps: bool = False,
    before_scoring: Callable[[], None] | None = None,
    keep_hidden: bool = True,
    posting_ids: Mapping[str, int] | None = None,
    prefer: Callable[[Job], bool] | None = None,
) -> Judged:
    """Filter, save, pre-filter, score, rank — in that order, and the order matters.

    **`keep_hidden=False`** (9 Dec, M34): a hidden job is saved only when it is a near miss. The rest
    are the corpus's own postings (the matcher's), which the corpus already keeps for everyone; with
    `posting_ids` given, only the jobs in it are left unsaved, so a job no posting stands behind — an
    alert's, an organisation's post — is saved hidden as before. **`posting_ids`** (job id or dedupe key
    → `postings.id`) goes onto each saved job's row. **`prefer`**: what it is true for is scored first,
    in the order it was otherwise in (the matcher's boost for the boards an account watches).

    **`log_steps`** (3 Dec, timing only): each step's time goes into the run's log as well as
    `Judged.took`. The shared pass asks for it; the search pipeline, which judges every round, adds
    its rounds up into one line instead, so they don't push its own steps out of the log.

    The filters run first because they are free (MATCH-01). The jobs are **saved next**, before
    anything is scored: a fit report belongs to a job, so the job has to exist first, and it
    means a run whose scoring fails still leaves the jobs on the list rather than losing them.
    Only then is the expensive step reached, on a pre-filtered shortlist (MATCH-05).

    **Only a batch or two of it, though.** `limit` is how many jobs this pass scores, defaulting
    to `config.scored_per_run` — eight at a time, two batches. A job takes about eleven seconds,
    so the forty this used to work through was seven minutes during which the shortlist showed
    nothing new: the broad search was done in the first quarter of that and then sat unreadable.
    What the rest of the pool does now is wait, listed, in `Store.jobs_needing_score` — and
    "Find more" calls up the next batch. Ordering is best-first, so a batch is always worse than
    the one before it and stopping early costs the least.

    **`asked`** (23 Nov): jobs the person asked to read — previews read in bulk — judged as a single
    "Read the full ad" is (`Store.read_preview`): never hidden for where they are (MATCH-01's
    exemption), and the fit bar not applied; `under_bar` then counts those scored under it, kept.

    **`only_these`** is the search pipeline's mode (SRCH-20, stage 4): score the jobs it just read,
    in the order discovery ranked them, and leave the rest of the pool alone. Without it a round
    of four postings would score the best four of a backlog of hundreds instead.

    **One transaction per scored job, not one for the lot.** Holding a write transaction open for
    the whole pass meant three things: no progress could be read until it was over, no other
    request could write to SQLite in the meantime, and a run that died lost every score it had
    already paid for. Committing per job fixes all three, and costs nothing semantically —
    re-running skips jobs that already have a valid fit report (SCH-02, COST-04), so a partially
    scored run is exactly what the next one expects. That is also what makes batching safe: a
    batch is just a pass that stopped early, which the pool already knew how to represent.

    **`before_scoring`** (3 Dec) is called, and waited for, only when there is something to score:
    the feeds' pass waits there for the board search (`run`). What waits for a score, and the day's
    allowance, are read again after it, so a job the board search scored meanwhile isn't scored
    twice and the allowance it spent isn't handed out again (MATCH-05). On 2 Dec the feeds waited
    seven minutes before their filters, then had nothing to score.
    """
    from ..db import state
    from ..services.store import Store

    runs = run_ids or {}
    out = Judged()

    # The free rules and the embedding pre-filter. Fast on a small list and *not* fast on a real
    # one — against 15 boards carrying 3,913 vacancies the filters alone are seconds, and the
    # pre-filter embeds every survivor locally — so it gets its own named stage rather than
    # looking like the first job taking an unexplained minute to score.
    checking = (
        f"Checking {len(jobs)} found against your profile's filters" if jobs else "Checking the shortlist for jobs still to score"
    )
    report(runs, phase="filtering", progress=progress_from, detail=checking)

    # Everything that is free: filter, store, pre-filter.
    step = time.monotonic()
    with transaction() as session:
        store = Store(session, now)
        cv = store.cv()
        profile = store.get_profile()
        saved = state.settings_data(session)
        weights = store.weights()
        model = saved["models"]["scoring"]
        demo_mode = get_settings().wera_demo_mode
        out.took["setup"] += _ms(step)

        step = time.monotonic()
        kept, hidden = filters.apply(jobs, profile, now, places=not asked)  # MATCH-01, before any model call
        out.took["rules"] += _ms(step)
        out.hidden = len(hidden)
    unsaved = 0
    if not keep_hidden:
        # 9 Dec (M34): the corpus keeps its hidden postings once, for everyone; the account keeps only
        # its near misses, and anything no posting stands behind.
        before = len(hidden)
        hidden = [j for j in hidden if _keeps_hidden(j, posting_ids)]
        unsaved = before - len(hidden)
    # The save in a transaction of its own, committed inside the pass's turn (`saving`, 3 Dec): the
    # feeds save beside the board search now, and each has to see what the other saved. It was one
    # transaction with the filters and the pre-filter; saved first and committed, the jobs stay on
    # the list even if what follows fails, which is what saving before scoring was for.
    step = time.monotonic()
    saved_jobs: list[Job] = []
    if kept or hidden:
        this_pass = _PASS.get()
        with saving():
            with transaction() as session:
                if this_pass is not None:
                    # T-06 across a pass's saves (`_Pass.saved`, 3 Dec): a job another channel saved
                    # earlier in the pass is merged into it, not saved again.
                    kept, hidden = this_pass.same_as_saved(kept), this_pass.same_as_saved(hidden)
                saved_jobs, out.new_ids = Store(session, now).upsert_jobs([*kept, *hidden], run_ids=runs, posting_ids=posting_ids)
            if this_pass is not None:
                this_pass.remember(saved_jobs)  # once committed, and still in turn
    out.took["save"] += _ms(step)
    out.visible_new = out.new_ids & {j.id for j in saved_jobs[: len(kept)]}
    if log_steps:
        took = out.took
        report(
            runs,
            phase="filtering",
            progress=progress_from,
            detail=checking,
            note=f"Filters: {len(jobs)} checked, {len(kept)} kept, {out.hidden} hidden in {_s(took['rules'])} "
            f"(CV and profile read in {_s(took['setup'])})",
            took_ms=took["setup"] + took["rules"],
        )
        report(
            runs,
            phase="filtering",
            progress=progress_from,
            detail=checking,
            note=f"Saved {len(saved_jobs)} job(s), {len(out.new_ids)} new, in {_s(took['save'])}"
            + (f"; {unsaved} hidden posting(s) left in the shared corpus" if unsaved else ""),
            took_ms=took["save"],
        )
    cfg = wera()

    def choose() -> tuple[list[Job], list[Job], int | None]:
        """What waits for a score, ranked, and this pass's slice of it under the day's allowance:
        `(waiting, chosen, allowance)`. Read again after `before_scoring` (3 Dec)."""
        with transaction() as session:
            store = Store(session, now)
            # Everything still waiting for a score, not just what this run turned up. A board search
            # skips URLs it already knows (SRCH-05), so a job left unscored by yesterday's cap was
            # never found again and so never scored — and a CV change invalidates every stored score
            # at once with nothing to recompute them. Both are the same omission, fixed in one place.
            #
            # Read from the database rather than unioned with `saved_jobs`, which is both simpler and
            # more correct: `upsert_jobs` has already written this run's finds, so these rows *are*
            # the merged jobs, and asking with `cached_evidence`'s own predicate means a re-sighting
            # whose score is still valid can't take a slot under the day's cap from one that has none.
            # `scope="review"` (18 Nov): the jobs the person is acting on. `scope="cv"` (6 Dec): a CV
            # save's — the review list, then the board and the fit-hidden jobs, best previous score first.
            step = time.monotonic()
            scoreable = store.jobs_needing_score(cv_version=cv.version, model=model, scope=scope)
            if only_these:
                mine = [j.id for j in saved_jobs[: len(kept)]]
                waiting = {j.id: j for j in scoreable}
                scoreable = [waiting[i] for i in dict.fromkeys(mine) if i in waiting]
            # MATCH-05's 24-hour ceiling, minus what that window has already spent. Counted here rather
            # than left to the batch arithmetic, because batching hands the cap out in instalments and
            # three "score more" clicks must not add up to more than one old run was allowed. None when
            # the person switched the limit off in Settings; the weekly budget still stops a call.
            allowance = store.score_allowance()
            per_run = cfg.scored_per_run if allowance is not None else cfg.surface.max
            take = limit if limit is not None else per_run
            if allowance is not None:
                take = min(take, allowance)
            out.took["pool"] += _ms(step)
            step = time.monotonic()
            # Ranked over the *whole* pool, then sliced. Ranking only the slice would mean each batch
            # was the best of an arbitrary subset rather than the best of what's left. A second
            # ranking (after `before_scoring`) reads its embeddings from the cache (`embed_cached`).
            ranked = (
                scoreable if only_these else prefilter.shortlist(scoreable, cv, demo_mode=demo_mode, top_n=max(len(scoreable), 1))
            )
            if prefer is not None and not only_these:
                # 9 Dec (M34): the matcher's boost — the boards the account watches are scored first.
                ranked = sorted(ranked, key=lambda j: not prefer(j))
        out.took["prefilter"] += _ms(step)  # 3 Dec, timing only: the ranking, and the commit
        return scoreable, ranked[:take], allowance

    scoreable, chosen, allowance = choose()
    if chosen and before_scoring is not None:
        # 3 Dec: only now, with something to score, does the pass wait (the feeds, for the board
        # search). Then the pool and the allowance again: the board search may have scored some of
        # these, and spent some of the day's allowance, while this pass filtered and saved.
        step = time.monotonic()
        before_scoring()
        out.took["waited"] += _ms(step)
        if log_steps and out.took["waited"] >= 1000:
            report(
                runs,
                phase="filtering",
                progress=progress_from,
                detail=checking,
                note=f"Waited {_s(out.took['waited'])} for the board search before scoring: its jobs are scored "
                "first, and the day's scoring allowance is read after them",
                took_ms=out.took["waited"],
            )
        scoreable, chosen, allowance = choose()
    out.pool = max(len(scoreable) - len(chosen), 0)
    if scoreable and not chosen and allowance == 0:
        with transaction() as session:
            out.errors.append(("DAILY_CAP", Store(session, now).score_cap_message()))
    if log_steps:
        took = out.took
        report(
            runs,
            phase="filtering",
            progress=progress_from,
            detail=checking,
            note=f"Pre-filter: {len(scoreable)} waiting for a score (read in {_s(took['pool'])}), ranked in "
            f"{_s(took['prefilter'])}, {len(chosen)} to score",
            took_ms=took["pool"] + took["prefilter"],
        )

    scored: list[tuple[Job, Any]] = []

    # A few at once (`scoring_workers`): each job is its own transaction and its own model call,
    # so nothing is shared but the run's progress, which is reported from this thread only.
    workers = 1 if engine().dialect.name == "sqlite" else max(1, cfg.scoring_workers)
    # 3 Dec: a job's `keywords.extract` runs beside its `fit.score` when a slot is free
    # (`fit.CALL_SLOTS`). Each call holds a database connection while it waits on the model, so the
    # batch's calls share `workers` slots: as many connections as before, never twice as many.
    slots = threading.BoundedSemaphore(workers) if workers > 1 else None
    this_pass = _PASS.get()  # 3 Dec: what this call shares with the rest of its pass (`_Pass`)

    def score_one(job: Job) -> tuple[Any, bool, str | None]:
        with slots if slots is not None else nullcontext():
            # Set inside `carried`'s own copy of the context, so it lasts for this job only.
            fit.CALL_SLOTS.set(slots)
            with transaction() as session:
                _check_cancelled(session, list(runs.values()))
                return fit.evidence_for(session, job, cv, model=model, now=now)

    queue_ = iter(chosen)
    pending: dict[Future, Job] = {}
    done = 0
    stopped = False
    # 22 Nov (SPEC 3.30): one span a batch, so scoring's share of a search shows in Logfire.
    batch = logfire.span("score batch n={n} workers={workers}", n=len(chosen), workers=workers)
    step = time.monotonic()  # 3 Dec, timing only
    with batch, ThreadPoolExecutor(max_workers=workers, thread_name_prefix="score") as pool:

        def start_next() -> None:
            job = next(queue_, None)
            if job is None or stopped:
                return
            # Reported as a job starts, not when it lands: the first score takes seconds, and the
            # screen should say what it is waiting for. Scoring is most of a run's wall clock, so
            # "Scoring 3 / 12" alone would leave the longest phase with nothing changing.
            report(
                runs,
                phase="scoring",
                # `progress_from` is where searching left off: a quarter of the bar for an intake
                # run, and zero for a re-score, which never searched for anything.
                progress=progress_from + (progress_to - progress_from) * (done / max(len(chosen), 1)),
                detail=f"Scoring {done + 1} of {len(chosen)} against your CV · {job.title} at {job.company}",
                done=done,
                total=len(chosen),
                stage=done / max(len(chosen), 1),
            )
            # `carried`: a pool thread starts as `local`, and a score is the account's row (2 Dec).
            pending[pool.submit(carried(score_one), job)] = job

        def widen() -> None:
            while len(pending) < workers:
                before = len(pending)
                start_next()
                if len(pending) == before:
                    break

        # One first, then the rest: a refused key or a spent budget is the same for every job, so
        # the run learns it from one call rather than from as many as there are workers. Once a
        # pass (3 Dec, `_Pass.probed`): a later batch of a pass whose provider has answered starts
        # `workers` wide. On 2 Dec every round of a search waited a whole score alone first.
        wide = this_pass is not None and this_pass.probed
        if wide:
            widen()
        else:
            start_next()
        while pending:
            finished, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in finished:
                job = pending.pop(future)
                done += 1
                evidence, was_scored, code = future.result()  # a cancellation raises here
                if evidence is None:
                    if code in STOPS_THE_RUN:
                        # The key, the credit and the budget are the same for every job in the
                        # list, so the rest would fail identically. Stopping saves the pointless
                        # round trips and leaves one legible error instead of a copy per job.
                        if not stopped:
                            remaining = len(chosen) - done + 1 - len(pending)
                            out.errors.append((code, f"{MESSAGES[code]} {remaining} job(s) were left unscored."))
                        stopped = True
                        continue
                    out.errors.append((code or "SCORE_FAILED", f"{job.title} at {job.company} couldn't be scored."))
                else:
                    out.scored += 1 if was_scored else 0
                    scored.append((job, fit.report_for(job, evidence, weights, now)))
                    wide = True  # widen once the provider has answered
                    if was_scored and this_pass is not None:
                        # A model call answered, not the cache: the key and the budget are known good.
                        this_pass.probed = True
                if wide:
                    widen()
                else:
                    start_next()

        batch.set_attributes({"scored": out.scored, "answered": len(scored), "stopped": stopped})
    out.took["scoring"] += _ms(step)
    step = time.monotonic()

    # Ranking is read back from the fit reports when the shortlist is listed, so the order here
    # only needs to exist — the store sorts on `fit.total`.
    fit.rank(scored)
    # MATCH-01 after scoring (19 Nov): a job under the fit bar is hidden, with its score as the
    # reason, and doesn't count towards the 8 a search aims for — so the search reads on.
    with transaction() as session:
        under = {
            j.id for j, _ in Store(session, now).fit_bar(((job.id, report.total) for job, report in scored), apply=not asked)
        }
    if not asked:
        out.visible_new -= under
    out.surfaced = len(scored) - (0 if asked else len(under))
    out.under_bar = len(under)
    out.unscored = len(out.visible_new - {job.id for job, _ in scored})
    if out.scored:
        if this_pass is not None:
            # OBS-03, once as the pass ends (`_one_pass`, 3 Dec) rather than after every round.
            this_pass.scored = True
        else:
            from ..services import analytics

            analytics.refresh_quietly()  # OBS-03: the new totals, for anyone reading `analytics`
    out.took["after"] += _ms(step)
    if log_steps and chosen:
        message = (
            f"Scored {len(scored)} of {len(chosen)} in {_s(out.took['scoring'])}, {workers} at once "
            f"(fit bar{'' if this_pass is not None else ' and analytics'} {_s(out.took['after'])})"
        )
        report(
            runs,
            phase="scoring",
            progress=progress_to,
            detail=message,
            note=message,
            took_ms=out.took["scoring"] + out.took["after"],
        )
    return out


async def run_rescore(run_id: str, channel: str = "rescore", scope: str = "board") -> dict[str, Any]:
    """A scoring-only pass on a worker thread, so the request that asked for it can return."""
    import asyncio

    try:
        return await asyncio.to_thread(rescore, run_id, channel, scope)
    finally:
        from ..llm.gateway import flush_unrecorded

        flush_unrecorded()


@_as_one_pass
def rescore(run_id: str, channel: str = "rescore", scope: str = "board") -> dict[str, Any]:
    """Judge jobs WERA already has, with no fetching at all (CV-08, SCH-02, MATCH-05).

    `rescore` recomputes what a CV change invalidated. (`score_more` — "Find more" — used to be the
    same pass; it now goes on to search when the backlog is short, and is `find_more`.) It is `judge` with nothing new to add, and
    all the work comes from `jobs_needing_score` — which is why this is so small. The real change
    was teaching `judge` to ask what still needs scoring, rather than scoring only what a run had
    just found; this exists so that can happen when the CV changes or when someone asks, instead
    of only when the next search is.
    """
    from ..db.models import IntakeRunRow

    now = now_ms()
    run_ids = {channel: run_id}
    summary: dict[str, Any] = {"new_jobs": 0, "scored": 0, "credits_saved": 0, "errors": []}

    if channel == "score_more":
        return find_more(run_id)

    try:
        # 6 Dec (M22): a CV save's pass (scope `"cv"`) re-scores every job it lists, not one batch:
        # the day's allowance (MATCH-05) and the week's budget (COST-01) are what stop it, as the
        # user asked. `judge` still takes the allowance off whatever limit it is given.
        limit = sys.maxsize if scope == "cv" else None
        judged = judge([], now=now, run_ids=run_ids, progress_from=0.0, scope=scope, limit=limit)
    except Cancelled:
        logfire.info("{channel} cancelled", channel=channel)
        return summary

    summary["scored"] = judged.scored
    summary["errors"] = judged.errors
    with transaction() as session:
        row = session.get(IntakeRunRow, run_id)
        if row is not None and row.status == "running":
            row.errors = [{"code": code, "message": message} for code, message in judged.errors]
            row.progress, row.phase = 1, "done"
            row.detail = None
            row.finish(now_ms())
            row.settled = True
            row.status = "partial" if judged.errors else "succeeded"
    logfire.info(
        "{channel} finished: {scored} job(s) judged, {pool} still waiting",
        channel=channel,
        scored=judged.scored,
        pool=judged.pool,
    )
    return summary


@_as_one_pass
def find_more(run_id: str) -> dict[str, Any]:
    """ "Find more" (SRCH-26): the next 8–12 — what's saved and unscored first, then the queue, then
    the plan's unsent searches (`search_pipeline.run`, mode "more")."""
    from ..db.models import IntakeRunRow
    from ..services.store import Store
    from . import search_pipeline

    now = now_ms()
    cfg = wera()
    caps = SearchCaps(
        max_queries=cfg.max_queries,
        max_pages=cfg.max_pages,
        max_credits=cfg.max_credits_per_run,
        max_serper_queries=cfg.max_serper_queries,
    )
    with transaction() as session:
        store = Store(session, now)
        week_left = max(0, store.firecrawl_week_cap() - store.credits_this_week())  # 15 Dec (M47): the plan's week
    caps.max_credits = min(caps.max_credits, week_left)
    cache = crawl_cache.CrawlCache.from_config(now)
    try:
        piped = search_pipeline.run({"score_more": run_id}, now=now, caps=caps, cache=cache, mode="more")
    except Cancelled:
        logfire.info("Find more cancelled")
        return {"new_jobs": 0, "scored": 0, "credits_saved": 0, "errors": []}

    with transaction() as session:
        row = session.get(IntakeRunRow, run_id)
        if row is not None and row.status == "running":
            row.queries, row.results = piped.queries, piped.results
            row.credits_used, row.credits_saved = piped.spend.credits_used, piped.spend.credits_saved
            row.local_pages, row.fallback_pages = piped.spend.local_pages, piped.spend.fallback_pages
            row.new_jobs, row.queued, row.total = len(piped.new_ids), piped.queued, piped.surfaced
            row.errors = [{"code": code, "message": message} for code, message in piped.errors]
            row.progress, row.phase, row.detail = 1, "done", None
            row.finish(now_ms())
            row.settled = True
            row.status = (
                "failed" if piped.errors and not piped.surfaced else "partial" if piped.errors or piped.partial else "succeeded"
            )
    return {
        "new_jobs": len(piped.new_ids),
        "scored": piped.surfaced,
        "credits_saved": piped.spend.credits_saved,
        "errors": piped.errors,
    }


async def run_intake(channels: list[str], run_ids: dict[str, str]) -> dict[str, Any]:
    """`run` on a worker thread, so a request can set a run off and return (UX-01)."""
    import asyncio

    try:
        return await asyncio.to_thread(run, channels, run_ids)
    finally:
        from ..llm.gateway import flush_unrecorded

        flush_unrecorded()


def _refusals_now() -> dict[str, int]:
    """This account's provider refusals today (`Guard.refusals_today`). Empty without Redis: nothing to say."""
    from ..sources import targets
    from ..sources.provider_guard import Guard

    try:
        return Guard(targets.connect(), "serper").refusals_today()
    except Exception:  # noqa: BLE001 — a summary without its refusals is still a summary
        return {}


def refusal_texts(delta: dict[str, int]) -> list[str]:
    """A run's refusals in the words its summary shows: "serper: your share of the day is used (12 not sent)"."""
    from ..sources.provider_guard import REFUSAL_WORDS

    totals: dict[tuple[str, str], int] = {}
    for key, count in delta.items():
        provider, reason = key.split("|", 1)
        totals[(provider, reason)] = totals.get((provider, reason), 0) + count
    texts = []
    for (provider, reason), count in sorted(totals.items()):
        asks = "search" if count == 1 else "searches"
        texts.append(f"{provider}: {REFUSAL_WORDS.get(reason, reason)} ({count} {asks} not sent)")
    return texts


def _record_refusals(run_ids: dict[str, str], before: dict[str, int]) -> None:
    """Write this pass's refusals onto each of its runs' rows. A row that can't be found is skipped."""
    from ..db.models import IntakeRunRow

    delta = {k: v - before.get(k, 0) for k, v in _refusals_now().items() if v - before.get(k, 0) > 0}
    if not delta:
        return
    texts = refusal_texts(delta)
    try:
        with transaction() as session:
            for run_id in run_ids.values():
                row = session.get(IntakeRunRow, run_id)
                if row is not None:
                    row.refusals = texts
    except Exception:  # noqa: BLE001 — the run is finished already; its summary just lacks the reasons
        logfire.exception("Couldn't write the refusals onto the run")


@_as_one_pass
def run(channels: list[str], run_ids: dict[str, str]) -> dict[str, Any]:
    """One intake pass over the given channels. Each channel's row is finished when its own work
    ends: the board search's as its pipeline returns, the others' after their shared judging."""
    from ..services.store import Store

    now = now_ms()
    cfg = wera()
    caps = SearchCaps(
        max_queries=cfg.max_queries,
        max_pages=cfg.max_pages,
        max_credits=cfg.max_credits_per_run,
        max_serper_queries=cfg.max_serper_queries,
    )
    summary: dict[str, Any] = {"new_jobs": 0, "scored": 0, "credits_saved": 0, "errors": []}
    # 31 Nov: what the provider guards refuse this account, before the run; the run's own refusals are
    # the difference after it, and they go into the summary the person sees (`_record_refusals`).
    refused_before = _refusals_now()

    # 3 Dec, timing only: getting ready before either channel starts, for the run's log. On 2 Dec it
    # was 21 s, most of it reading every saved job's JSON for its apply link.
    ready_started = time.monotonic()
    with transaction() as session:
        store = Store(session, now)
        profile = store.get_profile()
        links_started = time.monotonic()
        known_urls = store.known_apply_urls()
        links_ms = _ms(links_started)
        last_uid = store.inbox_last_uid()
        discover = "watchlist" in channels and discovery_due(store.ats_discovered_at(), now)
        # SRCH-12's own gate. Two kinds of discovery, two clocks: boards (ATS-05) ride the free
        # watchlist, sites ride the paid board search.
        find_sites = "board_search" in channels and sites_due(store.sites_discovered_at(), now)
        # The week's Firecrawl ceiling, alongside the run's own. Per-run caps bound one click; a
        # schedule (SCH-01's cron) clicks for the person, and without this nothing bounded a week.
        week_left = max(0, store.firecrawl_week_cap() - store.credits_this_week())  # 15 Dec (M47): the plan's week
        if week_left < caps.max_credits:
            caps.max_credits = week_left
            logfire.info("Weekly Firecrawl ceiling: {left} credit(s) left this week", left=week_left)

    # SRCH-10. Built outside any transaction, because the cache opens its own short ones — and
    # pruned here rather than on a timer, since a run is the only thing that adds to it.
    cache = crawl_cache.CrawlCache.from_config(now)
    if cache is not None:
        cache.prune()

    ready_ms = _ms(ready_started)
    report(
        run_ids,
        phase="queued",
        progress=0.02,
        note=f"Got ready in {_s(ready_ms)} ({len(known_urls)} saved links read in {_s(links_ms)})",
        took_ms=ready_ms,
    )

    # SRCH-20 (22 Nov): each channel finishes its own row when its own work ends. The board search
    # runs here, and its row is finished the moment its pipeline returns; the watchlist and the
    # inbox run beside it on their own thread and finish theirs after their own shared judging.
    # On 22 Nov the board search's row waited about four minutes behind the watchlist's 46 feeds
    # and the filter and score of their 2,297 jobs.
    board = "board_search" in channels
    side = [c for c in channels if c != "board_search"]
    board_done = threading.Event()
    held: list[ChannelOutcome] = []  # a board search that didn't judge its own jobs joins the shared pass
    side_summary: dict[str, Any] = {}

    def side_pass() -> None:
        outcomes = _fetch(
            side, profile=profile, now=now, run_ids=run_ids, known_urls=known_urls, last_uid=last_uid, discover=discover
        )
        # The fetch runs beside the board search, and so (3 Dec) do the merge, the filters and the
        # save; only the scoring waits for it (`judge`'s `before_scoring`), and only when there is
        # something to score. Both spend the day's scoring allowance, and one after the other a job
        # both found is scored once and the allowance can't be handed out twice (MATCH-05); a job
        # both found is saved once because the pass's saves take turns (`saving`). On 2 Dec the
        # feeds waited 7 minutes for the board search here, then found nothing to score.
        #
        # A cancelled side channel brings back nothing, but a board search held for the shared
        # pass is still judged and finished: its row would otherwise stay "running" (22 Nov).
        #
        # 9 Dec: the fetch still runs beside the board search (it is mostly waiting on the network),
        # but the collapse, filters and save now wait for it to finish. On 10 Dec a watchlist of
        # ~14,000 postings filtered for 110–145 s in the same process as the board search, and the
        # search's own work slowed under it — 267 lead texts took 27 s to embed, and its reads of
        # the jobs table ran 2–20 s against the watchlist's writes — for a 244 s search. The board
        # search is what the person is watching; the watchlist's jobs arrive after it.
        board_done.wait()
        if outcomes is not None or held:
            side_summary.update(
                _judge_and_finish(
                    [*held, *(outcomes or [])],
                    run_ids=run_ids,
                    now=now,
                    discover=discover,
                    find_sites=find_sites,
                    before_scoring=board_done.wait,
                )
            )

    failed: list[BaseException] = []

    def on_thread() -> None:
        try:
            side_pass()
        except BaseException as exc:  # noqa: BLE001 — handed back to `run`, which raises it
            failed.append(exc)

    if not board:
        board_done.set()
    worker: threading.Thread | None = None
    if side and board and _side_by_side():
        # The thread carries this one's context, so its spans sit under the same trace.
        worker = threading.Thread(target=contextvars.copy_context().run, args=(on_thread,), name="intake-side", daemon=True)
        worker.start()

    if board:
        try:
            outcome = _fetch(
                ["board_search"],
                profile=profile,
                now=now,
                run_ids=run_ids,
                known_urls=known_urls,
                caps=caps,
                cache=cache,
                find_sites=find_sites,
            )
            if cache is not None:
                cache.summary()
            # Beside a side pass that no longer waits for it (3 Dec), a board search that left its
            # jobs to the shared pass (the tests' stand-ins do) judges them here instead: the side
            # pass may have merged its own already. Its jobs are still saved in turn (`saving`) and
            # scored before the side pass's (`board_done`).
            if outcome and (outcome[0].judged or worker is not None):
                summary = _merge(summary, _judge_and_finish(outcome, run_ids=run_ids, now=now, find_sites=find_sites))
            elif outcome:
                held.extend(outcome)
        finally:
            board_done.set()
    elif cache is not None:
        cache.summary()

    if side and worker is None:
        side_pass()
    elif worker is not None:
        worker.join()
        if failed:
            raise failed[0]
    elif held:
        # A board search alone that left its jobs to the shared pass (the tests' stand-ins do).
        summary = _merge(summary, _judge_and_finish(held, run_ids=run_ids, now=now, find_sites=find_sites))
    summary = _merge(summary, side_summary)
    _record_refusals(run_ids, refused_before)

    logfire.info(
        "Intake finished: {new} new job(s), {scored} scored",
        new=summary["new_jobs"],
        scored=summary["scored"],
    )
    return summary


def _side_by_side() -> bool:
    """Whether the side channels run on their own thread: not on SQLite, whose single writer
    would make the two threads queue behind each other's transactions anyway."""
    return engine().dialect.name != "sqlite"


def _merge(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out = dict(a)
    for key in ("new_jobs", "scored", "credits_saved", "closed"):
        if key in b:
            out[key] = out.get(key, 0) + b[key]
    out["errors"] = [*a.get("errors", []), *b.get("errors", [])]
    return out


def _fetch(
    channels: list[str],
    *,
    profile: SearchProfile,
    now: int,
    run_ids: dict[str, str],
    known_urls: set[str],
    last_uid: int | None = None,
    discover: bool = False,
    caps: SearchCaps | None = None,
    cache: "crawl_cache.CrawlCache | None" = None,
    find_sites: bool = False,
) -> list[ChannelOutcome] | None:
    """Each channel's own fetch, one after another. None when the run was cancelled first."""
    outcomes: list[ChannelOutcome] = []
    for index, channel in enumerate(channels):
        try:
            with transaction() as session:
                _check_cancelled(session, list(run_ids.values()))
            tick = _ticker(run_ids, channel, index, len(channels))
            if channel == "watchlist":
                outcomes.append(from_watchlist(profile, now, discover=discover, tick=tick))
            elif channel == "board_search":
                mine = {channel: run_ids[channel]} if channel in run_ids else {}
                outcomes.append(
                    from_board_search(
                        profile, known_urls, caps or SearchCaps(), now, cache, tick, discover=find_sites, run_ids=mine
                    )
                )
            else:
                with transaction() as session:
                    outcomes.append(from_inbox(session, profile, last_uid, now, tick=tick))
        except Cancelled:
            logfire.info("Intake cancelled before {channel}", channel=channel)
            return None
        except ApiError as exc:
            outcomes.append(ChannelOutcome(channel=channel, errors=[(exc.code, exc.message)]))
        except Exception as exc:  # noqa: BLE001 — one channel never takes the run with it
            logfire.exception("Channel {channel} failed", channel=channel)
            outcomes.append(ChannelOutcome(channel=channel, errors=[("CHANNEL_FAILED", type(exc).__name__)]))
    return outcomes


def _ticker(run_ids: dict[str, str], channel: str, index: int, count: int) -> Progress:
    """The slice of the bar this channel owns, as something it can report into.

    Targeted at this channel's own row, not every row in the run: "7 / 16 queries" is a fact about
    the board search, and writing it onto the watchlist's row too would be a lie. `index` and
    `count` are among the channels fetched one after another on the same thread.
    """
    lo = SEARCH_SHARE * index / max(count, 1)
    hi = SEARCH_SHARE * (index + 1) / max(count, 1)
    mine = {channel: run_ids[channel]} if channel in run_ids else {}

    def tick(
        fraction: float,
        *,
        phase: str,
        detail: str | None = None,
        done: int,
        total: int,
        results: int,
        note: str | None = None,
        took_ms: int | None = None,
    ) -> None:
        progress = lo + (hi - lo) * min(max(fraction, 0.0), 1.0)
        report(
            mine,
            phase=phase,
            progress=max(progress, 0.02),
            detail=detail,
            done=done,
            total=total,
            results=results,
            stage=done / total if total else None,
            note=note,
            took_ms=took_ms,
        )

    # What a channel asks to learn whether its run was cancelled mid-fetch (the watchlist, 14 Dec).
    tick.run_ids = list(mine.values())  # type: ignore[attr-defined]
    return tick


def _judge_and_finish(
    outcomes: list[ChannelOutcome],
    *,
    run_ids: dict[str, str],
    now: int,
    discover: bool = False,
    find_sites: bool = False,
    before_scoring: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """The shared pass for `outcomes`' channels, then their rows finished: collapse, judge what
    the channels didn't judge themselves, close what the watchlist says is gone (ATS-03).

    `before_scoring` (3 Dec): what `judge` waits for before it scores anything — the board search,
    for the side channels. The wait goes into the run's log ("Waited … for the board search")."""
    from ..db.models import IntakeRunRow
    from ..services.store import Store

    summary: dict[str, Any] = {"new_jobs": 0, "scored": 0, "credits_saved": 0, "errors": []}
    mine = {o.channel: run_ids[o.channel] for o in outcomes if o.channel in run_ids}

    # Everything together, so a job found twice is scored once. Named, because on a run that
    # found a few hundred sightings this is seconds of silence between two long phases, and
    # silence between stages is what a frozen bar is made of.
    shared = {o.channel: run_ids[o.channel] for o in outcomes if not o.judged and o.channel in run_ids}
    found: list[Job] = []
    judged = Judged()
    if shared:
        total_found = sum(len(o.jobs) for o in outcomes)
        merging = f"Merging duplicates across {total_found} {'sighting' if total_found == 1 else 'sightings'}"
        report(shared, phase="collapsing", progress=SEARCH_SHARE, detail=merging)
        collapse_started = time.monotonic()
        found = dedupe.collapse([job for outcome in outcomes for job in outcome.jobs])
        # 3 Dec, timing only: the merge. The wait for the board search is `judge`'s note now, as it
        # happens only when there is something to score.
        collapse_ms = _ms(collapse_started)
        report(
            shared,
            phase="collapsing",
            progress=SEARCH_SHARE,
            detail=merging,
            note=f"Merged {total_found} sightings into {len(found)} in {_s(collapse_ms)}",
            took_ms=collapse_ms,
        )
        # Outside a transaction: `judge` opens one per scored job so progress is readable while it
        # works and the API is not locked out for the seven minutes that takes.
        #
        # Only the channels that didn't judge their own jobs. The board search's pipeline has
        # already saved and scored its 8–12 (SRCH-26); a shared pass after it, on a search-only
        # run, would go on to score up to twelve more from the backlog that nobody asked for.
        try:
            with transaction() as session:
                _check_cancelled(session, list(run_ids.values()))
            # 9 Dec (M34): a watchlist that read the corpus keeps only what is kept and the near misses of
            # its postings, each with its `posting_id`, and scores the boards the account watches first.
            corpus = [o.corpus for o in outcomes if o.corpus is not None and not o.judged]
            posting_ids = {k: v for matched in corpus for k, v in matched.posting_ids.items()} if corpus else None
            judged = judge(
                found,
                now=now,
                run_ids=shared,
                log_steps=True,
                before_scoring=before_scoring,
                # 20 Dec (Phase 2): a pass without the corpus keeps only kept jobs and near misses too.
                # Saving every hidden posting (~11,000 per account) made every later save slower, and a
                # hidden job that a profile change would keep is saved when a later pass keeps it.
                keep_hidden=False,
                posting_ids=posting_ids,
                prefer=(lambda job: any(matched.prefer(job) for matched in corpus)) if corpus else None,
            )
        except Cancelled:
            return summary

    # ATS-03's sweep walks every job the watchlist can speak for, so it is the last thing between
    # the final score and a finished run. Named for the same reason as `collapsing`: an unnamed
    # pause at 99% is where someone reloads the page.
    report(mine, phase="closing", progress=0.99, detail="Checking which saved jobs are still open")
    watchlist = next((o.feed for o in outcomes if o.channel == "watchlist" and o.feed is not None), None)

    with transaction() as session:
        store = Store(session, now)
        # The new jobs that reached the list (`visible_new`), as the board search counts its own. 14 Dec:
        # `new_ids` (every new row, hidden too) had a watchlist pass say "735 added to your list" when
        # the filters had kept 8 and none of them was new.
        new_ids, score_errors = judged.visible_new, judged.errors
        piped = [o for o in outcomes if o.judged]
        summary["new_jobs"] = len(new_ids) + sum(len(o.new_ids) for o in piped)
        summary["scored"] = judged.scored + sum(o.surfaced for o in piped)
        summary["credits_saved"] = sum(o.credits_saved for o in outcomes)
        summary["errors"] = score_errors

        # ATS-03, with the real feed: only a board that answered can close anything.
        sweep_started = time.monotonic()
        summary["closed"] = store.close_jobs(ats_feeds.closed_tokens(watchlist, store.ats_by_job())) if watchlist else 0
        # Only a read whose jobs were judged (saved) here, or that found none, moves its watermark.
        read_corpus = [o.corpus for o in outcomes if o.corpus is not None and (o.channel in shared or not o.jobs)]
        if read_corpus:
            from ..match import run as matching

            # 9 Dec (M34): ATS-03 from the corpus — a job whose posting closed after a complete snapshot
            # of its board — and then, with this pass's jobs saved, the watermark moves on.
            summary["closed"] += store.close_jobs(matching.closed_job_ids(session))
            for matched in read_corpus:
                matching.advance(session, matched.mark, now)
        # 3 Dec, timing only: the row is finished in this transaction, so the run's log can't take it.
        logfire.info("Closing sweep took {ms} ms", ms=_ms(sweep_started), closed=summary["closed"], channels=sorted(mine))

        for outcome in outcomes:
            row = session.get(IntakeRunRow, run_ids.get(outcome.channel, ""))
            if row is None:
                continue
            row.queries = outcome.queries
            row.results = outcome.results
            row.credits_used = outcome.credits_used
            row.credits_saved = outcome.credits_saved
            row.local_pages = outcome.local_pages
            row.fallback_pages = outcome.fallback_pages
            if outcome.judged:
                row.new_jobs, row.queued, scoring_errors = len(outcome.new_ids), outcome.queued, []
            else:
                row.new_jobs = len([j for j in found if j.id in new_ids and outcome.channel in {s.channel for s in j.sources}])
                scoring_errors = score_errors
            row.errors = [{"code": code, "message": message} for code, message in [*outcome.errors, *scoring_errors]]
            row.progress, row.phase = 1, "done"
            # A finished run has nothing it is doing, so nothing to say about it. The summary
            # line takes over from here (`runStatus`).
            row.detail = None
            row.finish(now_ms())
            row.settled = True
            # Finding jobs and scoring them fail separately. A channel that fetched nothing has
            # failed; one that fetched a list it couldn't finish scoring is partial, not a
            # success — "succeeded" next to forty unscored jobs reads as a lie.
            produced = outcome.jobs or outcome.surfaced or outcome.new_ids
            row.status = (
                "failed" if outcome.errors and not produced else "partial" if outcome.partial or scoring_errors else "succeeded"
            )
            # 15 Dec (M46): the funnel's search step, sent when this transaction commits. Counts only.
            capture(
                "search_finished",
                {
                    "channel": outcome.channel,
                    "status": row.status,
                    "new_jobs": row.new_jobs,
                    "results": row.results,
                    "duration_ms": row.duration_ms,
                },
                session=session,
            )
            if outcome.last_uid is not None:
                store.set_inbox_last_uid(outcome.last_uid)
            if outcome.channel == "watchlist" and discover:
                store.set_ats_discovered_at(iso(now))
            if outcome.channel == "board_search" and find_sites:
                # Written whether or not anything was proposed, so a provider outage doesn't make
                # every later run retry and spend the credits the gate exists to save.
                store.set_sites_discovered_at(iso(now))
            if not get_settings().wera_demo_mode:
                store.record_channel_stats(
                    outcome.channel,
                    queries=outcome.queries,
                    results=outcome.results,
                    new_jobs=row.new_jobs,
                    emails=outcome.emails,
                )
        session.flush()
    return summary

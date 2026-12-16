"""Previews read in bulk, at the person's ask (23 Nov, SRCH-26, SRCH-32).

"Read the full ad" reads one preview and waits for it. "Read the best 5 / 10 / 20" and "Read selected"
read many, as a run (`read_previews`) on the Jobs screen's run panel, with Cancel: the previews
`PREVIEW_ROUND` at a time — each round's lookups `strategist.LOOKUPS_AT_ONCE` at once, through the
search lookup client and its day's reserve (`lookups=True`; a hunted link needs none) — then scored
through `intake.judge`, as the person asked for them: never hidden for where they are (MATCH-01's
exemption) and the fit bar not applied, as for a single read. Every other rule still holds.

Before each round, the day's scoring limit (MATCH-05) and the week's model budget (COST-01): a round
is never read that can't be scored, and the run stops on either with its reason. A job read is found
by this run (`Store.upsert_jobs`), counted as added. The tracked link is never requested
(`previews.read_many`). The tally (`PreviewReadTally`) is kept as it goes, for the toast that ends it.
"""

import asyncio
import dataclasses
from typing import TYPE_CHECKING, Any

import logfire

from ..clock import now_ms
from ..config import sites
from ..db.session import owned, transaction
from ..errors import ApiError
from ..schemas.runs import PreviewReadTally
from ..sources import previews

if TYPE_CHECKING:
    from ..schemas.jobs import Job
    from ..schemas.profile import SearchProfile
    from ..sources.crawl_cache import CrawlCache

CHANNEL = "read_previews"
# Read this many at once: the lookups of one round go together, and the run's progress, its
# limits and Cancel are checked between rounds.
PREVIEW_ROUND = 5


def tally_key(run_id: str) -> str:
    return f"previews_read:{run_id}"


def read_live(
    batch: "list[Job]", *, profile: "SearchProfile", week_left: int, now: int, cache: "CrawlCache | None" = None
) -> previews.Read:
    """These previews read in full where their originals can be found (`previews.read_many`): one
    lookup each through the provider guard, with the day's lookups' reserve (23 Nov), and a page and
    `CLICK_CAPS`' credits each at most, never past what the week's Firecrawl credits have left. The
    one-preview "Read the full ad" and the bulk read both come through here."""
    from ..nodes import strategist
    from ..sources import browser, targets
    from ..sources.firecrawl_search import SearchOutcome
    from ..sources.provider_guard import Guard
    from ..sources.serper import Serper
    from .intake import normalise_with_model

    one = previews.CLICK_CAPS
    caps = dataclasses.replace(
        one, max_pages=one.max_pages * len(batch), max_credits=min(one.max_credits * len(batch), max(0, week_left))
    )
    try:
        redis = targets.connect()
    except ApiError:  # Redis down: the lookups go without the guard's shared answers
        redis = None
    looking = [p for p in batch if not previews.is_direct(p)]  # a hunted link is the posting (22 Nov)
    serper: Serper | None = None
    if looking:
        try:
            # Through the guard: the day's meter and the breaker apply to a click too.
            serper = Serper(
                max_queries=len(looking), window=strategist.RESOURCE_WINDOW, guard=Guard(redis, "serper"), lookups=True
            )
        except ApiError as exc:  # no Serper key: no lookup, and the summary is what there is
            logfire.warn("No lookup for {n} preview(s): {code}", n=len(looking), code=exc.code)
    with browser.session() as fetch_html:
        return previews.read_many(
            batch,
            serper=serper,
            sites=sites(),
            profile=profile,
            caps=caps,
            spend=SearchOutcome(),
            now=now,
            cache=cache,
            fetch_html=fetch_html,
            parse=normalise_with_model,
            redis=redis,
            lookups_at_once=strategist.LOOKUPS_AT_ONCE,
        )


def _read(batch: "list[Job]", *, profile: "SearchProfile", week_left: int, now: int) -> previews.Read:
    """The round read: live, or in the demo each fixture's full ad (DEMO-02: no request)."""
    from ..services.store import Store
    from ..settings import get_settings

    if not get_settings().wera_demo_mode:
        from ..sources import crawl_cache

        return read_live(batch, profile=profile, week_left=week_left, now=now, cache=crawl_cache.CrawlCache.from_config(now))
    out = previews.Read()
    with transaction() as session:
        store = Store(session, now)
        for preview in batch:
            job, original = store._read_in_full(preview)
            out.jobs.append(job)
            out.originals += int(original)
    return out


async def run_async(run_id: str, ids: list[str]) -> dict[str, Any]:
    """`run` on a worker thread, so the request that asked for it can return (UX-01)."""
    try:
        return await asyncio.to_thread(run, run_id, ids)
    finally:
        from ..llm.gateway import flush_unrecorded

        flush_unrecorded()


def run(run_id: str, ids: list[str]) -> dict[str, Any]:
    """Read and score these previews, in this order, as the run `run_id`. Returns its tally."""
    from ..db.models import IntakeRunRow, JobRow
    from ..services.store import Store, set_kv
    from . import intake

    now = now_ms()
    runs = {CHANNEL: run_id}
    tally = PreviewReadTally()
    errors: list[tuple[str, str]] = []
    total = len(ids)

    def keep_tally() -> None:
        with transaction() as session:
            set_kv(session, tally_key(run_id), tally.model_dump(mode="json"))

    try:
        for start in range(0, total, PREVIEW_ROUND):
            with transaction() as session:
                intake._check_cancelled(session, [run_id])
                store = Store(session, now)
                allowance = store.score_allowance()
                if allowance == 0:
                    # Nothing read that can't be scored: the lookups and the reads keep.
                    errors.append(("DAILY_CAP", store.score_cap_message()))
                    break
                try:
                    store._assert_budget()  # COST-01
                except ApiError as exc:
                    errors.append((exc.code, exc.message))
                    break
                rows = [owned(session, JobRow, i) for i in ids[start : start + PREVIEW_ROUND]]
                batch = [store._job(r) for r in rows if r is not None and r.status == "preview"]
                # The day's limit comes before the rest: what it leaves is read, and the run stops.
                capped = allowance is not None and len(batch) > allowance
                if capped:
                    batch = batch[:allowance]
                profile = store.get_profile()
                week_left = store.firecrawl_week_cap() - store.credits_this_week()  # 15 Dec (M47): the plan's
            if not batch:
                continue  # decided on, or read, since the run started
            share = 0.9 / total
            intake.report(
                runs,
                phase="harvesting",
                progress=start * share,
                detail=f"Reading {start + 1}–{start + len(batch)} of {total} · {batch[0].title} at {batch[0].company}",
                done=start,
                total=total,
            )
            got = _read(batch, profile=profile, week_left=week_left, now=now)
            tally.read += len(batch)
            tally.unread += len(got.unread)
            if got.jobs:
                judged = intake.judge(
                    got.jobs,
                    now=now,
                    run_ids=runs,
                    progress_from=start * share,
                    progress_to=(start + len(batch)) * share,
                    limit=len(got.jobs),
                    only_these=True,
                    asked=True,
                )
                on_list = len(judged.visible_new)
                tally.hidden += judged.hidden
                tally.under_bar += judged.under_bar
                tally.unscored += judged.unscored
                tally.added += max(on_list - judged.under_bar - judged.unscored, 0)
                errors += judged.errors
                if any(code in intake.STOPS_THE_RUN or code == "DAILY_CAP" for code, _ in judged.errors):
                    keep_tally()
                    break
            keep_tally()
            if capped:
                with transaction() as session:
                    errors.append(("DAILY_CAP", Store(session, now_ms()).score_cap_message()))
                break
    except intake.Cancelled:
        keep_tally()
        logfire.info("Reading previews cancelled")
        return tally.model_dump()
    except Exception:  # noqa: BLE001 — the run is finished as failed, never left "running"
        logfire.exception("Reading previews failed")
        errors.append(("READ_FAILED", "Reading the previews stopped on an error. Those not read are still in the list."))

    message = said(tally)
    intake.report(runs, phase="scoring", progress=1, note=message)
    with transaction() as session:
        set_kv(session, tally_key(run_id), tally.model_dump(mode="json"))
        row = session.get(IntakeRunRow, run_id)
        if row is not None and row.status == "running":
            row.new_jobs, row.results, row.done, row.total = (
                tally.added + tally.under_bar + tally.unscored,
                tally.read,
                tally.read,
                total,
            )
            row.errors = [{"code": code, "message": msg} for code, msg in errors]
            row.progress, row.phase, row.detail = 1, "done", None
            row.finish(now_ms())
            row.settled = True
            row.status = "failed" if errors and not tally.read else "partial" if errors else "succeeded"
    logfire.info("Read {read} preview(s) as asked: {message}", read=tally.read, message=message, errors=len(errors))
    return tally.model_dump()


def said(tally: PreviewReadTally) -> str:
    """The run's last line, as the toast puts it: "Read 10: 7 added to your list, 2 under your bar,
    1 couldn't be read". Only the parts that happened."""
    parts = [
        f"{tally.added} added to your list" if tally.added else "",
        f"{tally.under_bar} under your bar" if tally.under_bar else "",
        f"{tally.hidden} hidden by your profile" if tally.hidden else "",
        f"{tally.unscored} not scored yet" if tally.unscored else "",
        f"{tally.unread} couldn't be read" if tally.unread else "",
    ]
    return f"Read {tally.read}: {', '.join(p for p in parts if p) or 'nothing new'}"

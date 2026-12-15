"""The lifecycle sweep: asking whether the jobs WERA already found still exist.

Intake finds jobs. Nothing re-examined them. A posting a person was still deciding about could
have been taken down weeks earlier and WERA would have gone on ranking it, because closure
(ATS-03) needed an ATS identity that `board_search` jobs never have, and that was the only
re-check there was.

This is the other half of intake, and it is **free** — the employers' own public feeds and plain
HTTP, never Firecrawl (SRCH-13, ATS-06, NORM-07).

Deliberately **not** an intake channel. `CHANNELS` maps one-to-one onto `intake_runs` rows and
onto `ProfileChannels`, a validated user-facing toggle; a fourth channel would mean a contract
change, three more checkboxes, and a run row for something that fetched no jobs. It also has to
run when the watchlist channel is switched off, because jobs go stale regardless of how they were
found. So: its own graph, its own cron, and its figures in `kv` rather than in a phantom run.

Order matters and is cheapest-first:

1. **Feeds**, one fetch per employer. Positive evidence, exact dates, and it costs one request
   per board however many jobs sit behind it.
2. **HTTP**, for everything a feed can't answer for — the board-search jobs that were previously
   uncheckable at all.
3. **Archive**, which only now has an honest clock to read (see `Store.archive_stale`).
"""

from typing import Any

import logfire

from ..clock import iso, now_ms, parse_ms
from ..db.session import transaction
from ..settings import get_settings
from ..sources import normalise

# How long before the sweep will run again. SPEC §11.3 permits polling "at most daily", so the
# floor is the compliance boundary, not a performance tweak — and it is enforced here rather than
# by the cron being the only caller, so `wera recheck` is safe to run by hand.
MIN_HOURS_BETWEEN = 20

# Committed per board and per batch of HTTP checks rather than once at the end. A sweep that dies
# halfway must keep the answers it already spent wall-clock time on, which is `judge`'s reasoning
# about scoring applied to the same problem.
HTTP_BATCH = 25


def due(last: str | None, now: int) -> bool:
    """Whether the sweep may run. Demo mode never sweeps: it makes no outbound request (DEMO-02)."""
    if get_settings().wera_demo_mode:
        return False
    if not last:
        return True
    try:
        return now - parse_ms(last) >= MIN_HOURS_BETWEEN * 60 * 60 * 1000
    except (ValueError, TypeError):
        return True


def run(*, force: bool = False) -> dict[str, Any]:
    """One pass. Returns what it did; raises nothing a caller needs to handle."""
    from ..config import wera
    from ..services.store import Store

    now = now_ms()
    cfg = wera().lifecycle

    with transaction() as session:
        store = Store(session, now)
        if not force and not due(store.rechecked_at(), now):
            return {"skipped": "not due"}

    summary = {"checked": 0, "closed": 0, "confirmed": 0, "unconfirmed": 0, "archived": 0, "from_corpus": 0}

    summary["closed"] += _by_feed(now, cfg.max_boards_per_sweep, summary)
    _by_http(now, cfg.max_http_checks, summary)

    with transaction() as session:
        store = Store(session, now)
        summary["archived"] = store.archive_stale(cfg.archive_after_days)
        store.set_recheck(summary)

    logfire.info(
        "Lifecycle sweep: {checked} checked, {closed} closed, {unconfirmed} unconfirmed, {archived} archived",
        **summary,
    )
    return summary


def _by_feed(now: int, max_boards: int, summary: dict[str, int]) -> int:
    """ATS-03 + ATS-06: close what an employer's own feed no longer lists, and date the rest.

    `closed_tokens` needs no change — only the `FeedResult` handed to it gets wider, because
    `fetch_boards` is given every board a stored job names rather than only the watched ones.
    """
    from ..config import wera
    from ..services.store import Store
    from ..sources import ats_feeds

    with transaction() as session:
        known = Store(session, now).ats_by_job()
        # 13 Dec (M37): what the corpus already answers for, without fetching a board.
        answered = from_corpus(session, list(known), now) if known and wera().lifecycle.from_corpus else {}
    if not known:
        return 0

    gone = [j for j, verdict in answered.items() if verdict == "gone"]
    live = {j for j, verdict in answered.items() if verdict == "open"}
    rest = {j: ats for j, ats in known.items() if j not in answered}
    if rest:
        # Worst-informed first, so a capped sweep still makes progress round the estate.
        boards = [f"{a.vendor}:{a.board_token}" for a in rest.values()]
        result = ats_feeds.fetch_boards(boards, limit=max_boards)
        if result.errors:
            logfire.info("{count} board(s) didn't answer; nothing closed for them", count=len(result.errors))
        fetched_gone = ats_feeds.closed_tokens(result, rest)
        gone += fetched_gone
        live |= {j for j in rest if j not in fetched_gone and _board_of(rest[j]) in result.answered}

    with transaction() as session:
        store = Store(session, now)
        closed = store.close_jobs(gone)
        for job_id in live:
            store.record_liveness(job_id, confirmed=True)
    summary["checked"] += len(live) + len(gone)
    summary["confirmed"] += len(live)
    summary["from_corpus"] += len(answered)
    return closed


def from_corpus(session: Any, job_ids: list[str], now: int) -> dict[str, str]:
    """13 Dec (M37): job id → "gone" or "open" for the jobs the shared corpus can answer for, so the
    sweep doesn't fetch their boards. A job is matched to its posting by `posting_id`, or by key for a
    job saved before there was one (a posting's key is the job's `dedupe_key`), and only to an
    employer's board's posting ("ats").

    * **Gone**: the posting is closed (`postings.closed_at`). The crawler closes one only after a
      complete snapshot of a board that answered, so that is positive evidence, however old.
    * **Open**: the posting is open and the crawler read its board in the last
      `crawler.refresh.max_hours`, successfully — otherwise "open" means only that nobody has looked.

    Every other job is left out, and the sweep fetches its board as before."""
    from sqlalchemy import select

    from ..config import wera
    from ..db.models import CompanyRow, JobRow, PostingRow

    chunk_size = 500
    jobs: dict[str, tuple[int | None, str]] = {}
    for start in range(0, len(job_ids), chunk_size):
        chunk = job_ids[start : start + chunk_size]
        for job_id, posting_id, key in session.execute(
            select(JobRow.id, JobRow.posting_id, JobRow.dedupe_key).where(JobRow.id.in_(chunk))
        ):
            jobs[job_id] = (posting_id, key)
    ids = sorted({p for p, _k in jobs.values() if p is not None})
    keys = sorted({k for p, k in jobs.values() if p is None})
    by_id: dict[int, tuple[str | None, str, str | None]] = {}
    by_key: dict[str, tuple[str | None, str, str | None]] = {}
    columns = (PostingRow.id, PostingRow.key, PostingRow.closed_at, PostingRow.vendor, PostingRow.board_token)
    for wanted, column in ((ids, PostingRow.id), (keys, PostingRow.key)):
        for start in range(0, len(wanted), chunk_size):
            rows = session.execute(
                select(*columns).where(column.in_(wanted[start : start + chunk_size]), PostingRow.source_kind == "ats")
            ).all()
            for posting_id, key, closed_at, vendor, token in rows:
                by_id[posting_id] = by_key[key] = (closed_at, vendor, token)
    tokens = sorted({t for _c, _v, t in by_id.values() if t})
    fresh_since = iso(now - int(wera().crawler.refresh.max_hours * 3_600_000))
    fresh: set[tuple[str, str]] = set()
    for start in range(0, len(tokens), chunk_size):
        for vendor, token, checked, status, due_at in session.execute(
            select(
                CompanyRow.vendor, CompanyRow.token, CompanyRow.last_checked_at, CompanyRow.last_status, CompanyRow.next_due_at
            ).where(CompanyRow.token.in_(tokens[start : start + chunk_size]))
        ):
            # `next_due_at` is the crawler's: a board only the per-account watchlist read has none.
            if status == "ok" and due_at is not None and checked is not None and checked >= fresh_since:
                fresh.add((vendor, token))
    out: dict[str, str] = {}
    for job_id, (posting_id, key) in jobs.items():
        found = by_id.get(posting_id) if posting_id is not None else by_key.get(key)
        if found is None:
            continue
        closed_at, vendor, token = found
        if closed_at is not None:
            out[job_id] = "gone"
        elif (vendor, token) in fresh:
            out[job_id] = "open"
    return out


def _board_of(ats: Any) -> str:
    return f"{ats.vendor}:{ats.board_token}"


def _by_http(now: int, max_checks: int, summary: dict[str, int]) -> None:
    """SRCH-13, for the jobs no feed can speak for — which is most board-search jobs.

    A `gone` verdict closes; `likely_gone` and `unknown` only record that the question was asked.
    That asymmetry is the whole policy: a board that blocks a bot must never prune a shortlist.
    """
    from ..services.store import Store
    from ..sources import browser
    from ..sources import liveness as live

    with transaction() as session:
        store = Store(session, now)
        # Jobs a feed already answered for were confirmed moments ago, so they sort last anyway.
        candidates = [j for j in store.recheck_candidates(max_checks) if j.ats is None and j.apply_url]

    # One browser for the sweep, started only if a page actually turns out to need rendering
    # (`browser.session` is lazy). Most pages answer in plain HTML and never reach it.
    verdicts: list[tuple[str, str]] = []
    with browser.session() as fetch_html:
        for job in candidates:
            verdict = _api_verdict(job) or live.check(job.apply_url, fetch_html=fetch_html)
            verdicts.append((job.id, verdict))
            if len(verdicts) >= HTTP_BATCH:
                _apply(now, verdicts, summary)
                verdicts = []
    if verdicts:
        _apply(now, verdicts, summary)


def _api_verdict(job: Any) -> str | None:
    """A job API's own answer on whether its job is open, for the APIs that have one; None for
    every other job. Himalayas (22 Nov): its status endpoint, 410 closed and 200 open, through
    the guard — its terms ask that expired jobs are removed, and the job's page is never fetched,
    not even when the endpoint can't say."""
    if job.via != "himalayas":
        return None
    from ..sources.feeds import himalayas

    return himalayas.status(job.via_url, _guard("himalayas"))


def _guard(provider: str) -> Any:
    """The provider's guard on the shared Redis; one that does nothing when Redis won't answer."""
    from ..sources.provider_guard import Guard
    from ..sources.targets import connect

    try:
        return Guard(connect(), provider)
    except Exception:  # noqa: BLE001 — without Redis the guard is a no-op, not a failure
        return Guard(None, provider)


def _apply(now: int, verdicts: list[tuple[str, str]], summary: dict[str, int]) -> None:
    from ..services.store import Store

    with transaction() as session:
        store = Store(session, now)
        gone = [job_id for job_id, verdict in verdicts if verdict == "gone"]
        summary["closed"] += store.close_jobs(gone)
        for job_id, verdict in verdicts:
            if verdict == "gone":
                continue
            store.record_liveness(job_id, confirmed=verdict == "open")
            summary["confirmed" if verdict == "open" else "unconfirmed"] += 1
        summary["checked"] += len(verdicts)


async def run_async(*, force: bool = False) -> dict[str, Any]:
    """On a worker thread, so the scheduler's event loop isn't blocked by HTTP."""
    import asyncio

    return await asyncio.to_thread(run, force=force)


def describe(last: dict[str, Any]) -> str:
    """One readable line for the Jobs screen, or empty when there is nothing to say."""
    if not last or not last.get("checked"):
        return ""
    parts = [f"Checked {last['checked']} posting(s)"]
    if last.get("closed"):
        parts.append(f"{last['closed']} closed")
    if last.get("unconfirmed"):
        parts.append(f"{last['unconfirmed']} couldn't be confirmed")
    if last.get("archived"):
        parts.append(f"{last['archived']} archived")
    return ", ".join(parts) + "."


__all__ = ["describe", "due", "iso", "run", "run_async"]


# LIFE-05 (14 Nov): one job, when the person is about to act on it. A job opened today was
# probably checked by nobody — the daily sweep is off by default (SCH-05) — so the moments that
# matter check for themselves: opening a job's details, and before a pack is drafted for it.
RECHECK_ONE_AFTER_HOURS = 20


# Before a pack, the person is waiting on the answer: a check that can't answer in this long is
# "unknown", and the pack goes ahead.
CHECK_ONE_TIMEOUT_SECONDS = 8.0


def check_one(job_id: str, *, force: bool = False) -> str:
    """Ask whether one job is still open, free: its employer's feed if it has one, else its page.
    Returns the verdict ("open", "gone", "likely_gone", "unknown", or "skipped" when it was checked
    in the last `RECHECK_ONE_AFTER_HOURS` and not forced). A `gone` closes the job (ATS-03)."""
    from ..services.store import Store
    from ..sources import ats_feeds
    from ..sources import liveness as live

    if get_settings().wera_demo_mode:
        return "skipped"  # DEMO-02: no outbound request
    now = now_ms()
    with transaction() as session:
        store = Store(session, now)
        job = store._job(store._job_row(job_id))
    if job.status in ("closed", "hidden", "rejected", "archived", "preview"):
        return "skipped"
    # 21 Nov: a job API's tracked link — all a preview read without its original has — is never
    # requested, to check it or for anything else (SRCH-32).
    if normalise.is_tracked_link(job.apply_url):
        return "skipped"
    if not force and job.last_checked_at and now - parse_ms(job.last_checked_at) < RECHECK_ONE_AFTER_HOURS * 3_600_000:
        return "skipped"
    if (asked := _api_verdict(job)) is not None:
        verdict = asked
    elif job.ats is not None:
        board = _board_of(job.ats)
        result = ats_feeds.fetch_boards([board], limit=1)
        if board in result.answered:
            verdict = "gone" if ats_feeds.closed_tokens(result, {job.id: job.ats}) else "open"
        else:
            verdict = live.check(job.apply_url, timeout=CHECK_ONE_TIMEOUT_SECONDS)
    else:
        verdict = live.check(job.apply_url, timeout=CHECK_ONE_TIMEOUT_SECONDS)
    with transaction() as session:
        store = Store(session, now)
        if verdict == "gone":
            store.close_jobs([job.id])
        else:
            store.record_liveness(job.id, confirmed=verdict == "open")
    logfire.info("Checked {job_id} before acting on it: {verdict}", job_id=job.id, verdict=verdict)
    return verdict


async def check_one_async(job_id: str) -> str:
    import asyncio

    return await asyncio.to_thread(check_one, job_id)

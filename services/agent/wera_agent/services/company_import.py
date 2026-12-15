"""`wera companies import` (A4, 30 Nov): the boards WERA knew before the shared table, restored into it.

Four places hold them. They are read in this order, and a board named by more than one is one candidate:

1. the finance-era `config/companies.yaml` in a git commit (default `fa28754`, 46 entries);
2. the ATS identity of every open job in the live database (read only, all accounts);
3. a scratch restore: a Postgres database a dump was restored into (`scratch_url`), and an SQLite
   backup, copied before it is opened (`sqlite_path`). The live database is never read for this.

Every candidate is confirmed by one live feed fetch, the same rule as discovery (`ats_discovery.confirm`):
it must answer and have open jobs. A board already in service is not fetched again. A dry run reads and
fetches and writes nothing. A real run writes in one transaction, and a rerun finds nothing new to write.

3 Dec: a job's board used to come only from the `ats` identity it carried, which only feed jobs and the
three original vendors' links get, so a Workable or Teamtailor job found by a Google search (Serper) or
the hunt never seeded its employer's board. A job with no usable identity is now read through its apply
link too (`ats_discovery.board_from_url`, all nine vendors). Those link-only boards are guesses until a
fetch confirms them, so at most `JOB_URL_LIMIT` of them are fetched a pass; the rest wait for the next.
`adopt_from_jobs` is the same pass over a given set of jobs, for wherever search results are saved, and
caps every fetch it makes, not only the link-only ones.
"""

import json
import shutil
import sqlite3
import subprocess
import tempfile
from collections import Counter
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import logfire
import yaml
from sqlalchemy import literal_column, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from ..config import Company
from ..db.models import JobRow, Json
from ..db.session import make_engine, transaction
from ..domain.text import title_case
from ..schemas.jobs import Ats
from ..sources import ats_discovery, ats_feeds
from . import companies as watchlist

# No git source by default (1 Dec): the finance-era boards are found again by discovery's search relevance, not restored from history.
DEFAULT_REF = None
REPO_FILE = "config/companies.yaml"
CLOSED = ("closed", "archived")
LIVE_DATABASE_NAME = "wera"
SOURCE_GIT = "git"
SOURCE_LIVE = "live jobs"
SOURCE_SCRATCH = "scratch restore"
SOURCE_SQLITE = "SQLite backup"
SOURCE_SAVED = "saved jobs"
# Link-only boards fetched to confirm them, per pass: a search saving 300 jobs must not mean 300 fetches.
JOB_URL_LIMIT = 20
# 8 Dec (M33): a board of a vendor `ats_vendors` holds back: recorded, not fetched (`companies.record_held`).
SWITCHED_OFF = "switched off"


@dataclass(frozen=True)
class Board:
    """A board as one source names it, before the live fetch."""

    vendor: str
    token: str
    name: str | None = None
    matched: str | None = None
    discovered_on: date | None = None
    # How the watchlist should hold it: discovery (retirable), manual (never retired) or jobs.
    origin: str = watchlist.SOURCE_JOBS
    # Read from a job's apply link rather than an identity a feed or a file gave (3 Dec): capped per pass.
    from_url: bool = False


@dataclass
class SourceCount:
    label: str
    entries: int = 0  # what the source holds, before any filter
    boards: int = 0  # the usable boards it gave


@dataclass
class Candidate:
    vendor: str
    token: str
    name: str | None
    matched: str | None
    discovered_on: date | None
    origin: str
    sources: list[str] = field(default_factory=list)
    from_url: bool = False  # every source named it only by a job's apply link

    @property
    def key(self) -> str:
        return watchlist.board_key(self.vendor, self.token)


@dataclass
class Outcome:
    candidate: Candidate
    # in service · answered · no jobs · didn't answer · paused (the vendor's breaker held it back) ·
    # switched off (its vendor is held back by `ats_vendors`, 8 Dec: recorded, never fetched)
    state: str
    company: Company
    jobs: int = 0


@dataclass
class Report:
    sources: list[SourceCount]
    distinct: int = 0
    demo_left_out: int = 0
    outcomes: list[Outcome] = field(default_factory=list)
    written: int = 0
    dry_run: bool = True
    held_back: int = 0  # link-only boards over `JOB_URL_LIMIT`, left for the next pass
    # 9 Dec (M36): boards a recent pass already fetched without confirming (`skip`), not fetched again yet,
    # and the candidates a pass kept (what a dry run would have fetched).
    tried_recently: int = 0
    candidates: list[Candidate] = field(default_factory=list)


def _organisation_hosts() -> set[str]:
    from ..config import organisations_file

    return {o.host.lower() for o in organisations_file().organisations}


def _usable(vendor: Any, token: Any) -> bool:
    """A board WERA has a feed for, with a token its feed takes (`ats_feeds.is_board`, so an
    international organisation's `workday` post isn't taken for an employer's board). Demo boards are
    left out later, in `merge`."""
    return ats_feeds.is_board(vendor, token)


def git_text(ref: str) -> str:
    """The companies file as it stood at `ref`. The commit must be in this repository's history."""
    return subprocess.run(
        ["git", "show", f"{ref}:{REPO_FILE}"],
        cwd=Path(__file__).parent,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def from_git(ref: str) -> tuple[SourceCount, list[Board]]:
    data = yaml.safe_load(git_text(ref)) or {}
    entries = [e for e in (data.get("companies") or []) if isinstance(e, dict)]
    boards = []
    for entry in entries:
        if not _usable(entry.get("vendor"), entry.get("token")):
            continue
        discovered = entry.get("discovered_on")
        # A file entry with no discovery date was a person's own; the rest were found by a search and retire.
        origin = watchlist.SOURCE_DISCOVERY if discovered and not entry.get("pinned") else watchlist.SOURCE_MANUAL
        boards.append(
            Board(
                vendor=entry["vendor"],
                token=entry["token"].strip(),
                name=(entry.get("name") or None),
                matched=entry.get("matched") or None,
                discovered_on=date.fromisoformat(str(discovered)) if discovered else None,
                origin=origin,
            )
        )
    return SourceCount(f"git {ref}:{REPO_FILE}", entries=len(entries), boards=len(boards)), boards


def _apply_link(data: dict[str, Any]) -> str | None:
    link = data.get("applyUrl") or data.get("apply_url") or data.get("url")
    return link if isinstance(link, str) else None


def boards_from_jobs(job_data: Iterable[Any]) -> tuple[int, list[Board]]:
    """The boards the stored jobs name: their own `ats` identity, else their apply link. Returns (jobs read, boards)."""
    seen: list[Board] = []
    read = 0
    for data in job_data:
        if not isinstance(data, dict):
            continue
        read += 1
        # Stored camelCase (`boardToken`), so it is read through the model, as `Store.ats_by_job` reads it.
        try:
            ats = Ats.model_validate(data.get("ats") or {})
        except ValueError:
            ats = None
        # 8 Dec (M31): with the job's title as the board's matched title, so the board has role
        # families and `companies.adopt` can hand it to every account whose titles fit, not only keep
        # it for closing jobs.
        title = data.get("title") or None
        if ats is not None and _usable(ats.vendor, ats.board_token):
            seen.append(Board(vendor=ats.vendor, token=ats.board_token.strip(), matched=title))
            continue
        # No identity WERA can fetch by (a search or hunt result, or an international organisation's
        # post): the apply link may still sit on one of the vendors' boards.
        board = ats_discovery.board_from_url(_apply_link(data) or "")
        if board is not None and _usable(*board):
            seen.append(Board(vendor=board[0], token=board[1], matched=title, from_url=True))
    return read, seen


def _open_jobs() -> list[Any]:
    """Read only: every account's open jobs, as just the parts `boards_from_jobs` reads.

    3 Dec: only `ats` and the links, not the whole JSON. The full rows are ~9 KB each, and reading all
    of them took 12 s on Supabase (`Store.known_apply_urls` had the same problem). The weekly
    discovery pass calls this now, so it pays that cost on every run."""
    with transaction() as session:
        # 9 Dec: from `brief` on Postgres (`db.light`), as every read of a few fields across all jobs.
        data = literal_column("jobs.brief", Json) if session.get_bind().dialect.name == "postgresql" else JobRow.data
        rows = session.execute(
            select(
                JobRow.title, data["ats"], data["applyUrl"].as_string(), data["apply_url"].as_string(), data["url"].as_string()
            )
            .where(JobRow.status.not_in(CLOSED))
            .execution_options(all_accounts=True)
        ).all()
    return [
        {"title": title, "ats": ats, "applyUrl": apply, "apply_url": apply_snake, "url": url}
        for title, ats, apply, apply_snake, url in rows
    ]


def from_live() -> tuple[SourceCount, list[Board]]:
    """Read only: the live database's open jobs, every account's, for the ATS identity each one carries."""
    read, boards = boards_from_jobs(_open_jobs())
    return SourceCount(SOURCE_LIVE, entries=read, boards=len(boards)), boards


def refuse_live(url: str) -> None:
    """A scratch URL must not be the live database. Its name is `wera`, or it is the configured live URL."""
    from ..settings import get_settings

    name = make_url(url).database or ""
    live = get_settings().database_url
    if name == LIVE_DATABASE_NAME or (live and make_url(url) == make_url(live)):
        raise ValueError(f"{name or 'that database'} is the live database; restore the dump into a scratch database instead")


def from_scratch(url: str) -> tuple[SourceCount, list[Board]]:
    refuse_live(url)
    engine = make_engine(url)
    try:
        with sessionmaker(bind=engine)() as session:
            rows = session.scalars(
                select(JobRow.data).where(JobRow.status.not_in(CLOSED)).execution_options(all_accounts=True)
            ).all()
    finally:
        engine.dispose()
    read, boards = boards_from_jobs(rows)
    label = f"{SOURCE_SCRATCH} ({make_url(url).database})"
    return SourceCount(label, entries=read, boards=len(boards)), boards


def from_sqlite(path: Path) -> tuple[SourceCount, list[Board]]:
    """An SQLite backup, copied before it is opened, so the file itself is never written or locked."""
    with tempfile.TemporaryDirectory() as scratch:
        copy = Path(scratch) / "backup.db"
        shutil.copy2(path, copy)
        con = sqlite3.connect(f"file:{copy}?mode=ro", uri=True)
        try:
            raw = [r[0] for r in con.execute("SELECT data FROM jobs WHERE status NOT IN ('closed', 'archived')")]
        finally:
            con.close()
    datas = [json.loads(r) if isinstance(r, str) else r for r in raw if r]
    read, boards = boards_from_jobs(datas)
    return SourceCount(f"{SOURCE_SQLITE} ({path.name})", entries=read, boards=len(boards)), boards


def merge(sources: list[tuple[SourceCount, list[Board]]]) -> tuple[list[Candidate], int]:
    """One candidate per board, from every source that names it. Returns (candidates, demo boards left out).

    The first source to name a board gives its name and origin, so the file's dates and matched titles
    survive over a bare job's identity."""
    by_key: dict[str, Candidate] = {}
    demo = 0
    for count, boards in sources:
        for board in boards:
            if ats_discovery.DEMO_TOKEN.search(board.token):
                demo += 1
                continue
            key = watchlist.board_key(board.vendor, board.token)
            found = by_key.get(key)
            if found is None:
                found = by_key[key] = Candidate(
                    vendor=board.vendor,
                    token=board.token,
                    name=board.name,
                    matched=board.matched,
                    discovered_on=board.discovered_on,
                    origin=board.origin,
                    from_url=board.from_url,
                )
            else:
                if found.origin == watchlist.SOURCE_JOBS and board.origin != watchlist.SOURCE_JOBS:
                    found.origin = board.origin
                # Named by an identity anywhere, it is no longer a guess, and not capped as one.
                found.from_url = found.from_url and board.from_url
            if count.label not in found.sources:
                found.sources.append(count.label)
    return list(by_key.values()), demo


def hold_back(
    candidates: list[Candidate], *, in_service: set[str], limit: int, links_only: bool = True
) -> tuple[list[Candidate], int]:
    """Keeps at most `limit` candidates that would need a fetch; the rest wait for the next pass.

    A board in service costs no fetch, so it never counts. With `links_only` (the import), a board some
    identity named is not a guess and isn't counted either; without it every fetch counts.
    Returns (the candidates kept, how many were held back)."""
    kept: list[Candidate] = []
    fetching = held = 0
    for cand in candidates:
        # A board of a vendor `ats_vendors` holds back is recorded, not fetched, so it costs no fetch either.
        fetches = cand.key not in in_service and ats_feeds.vendor_allowed(cand.vendor)
        if (cand.from_url or not links_only) and fetches:
            if fetching >= limit:
                held += 1
                continue
            fetching += 1
        kept.append(cand)
    return kept, held


def confirm_all(
    candidates: list[Candidate],
    *,
    in_service: set[str],
    redis: Any | None,
    fetch: Callable[[Company], ats_feeds.Fetched] | None = None,
) -> list[Outcome]:
    """One live fetch per candidate not already in service. A board in service is left alone.

    9 Dec (M36): `fetch` reads one board (default `ats_feeds.fetch_one` with `redis`); a pass that may
    confirm thousands passes the crawler's paced read (`board_discovery.paced_fetch`)."""
    outcomes: list[Outcome] = []
    for cand in candidates:
        provisional = Company(
            name=cand.name or title_case(cand.token),
            vendor=cand.vendor,  # type: ignore[arg-type]
            token=cand.token,
            discovered_on=cand.discovered_on,
            matched=cand.matched,
        )
        if cand.key in in_service:
            outcomes.append(Outcome(cand, "in service", provisional))
            continue
        if not ats_feeds.vendor_allowed(cand.vendor):
            outcomes.append(Outcome(cand, SWITCHED_OFF, provisional))
            continue
        got = fetch(provisional) if fetch is not None else ats_feeds.fetch_one(provisional, redis=redis)
        if got.error:
            outcomes.append(Outcome(cand, "paused" if got.paused else "didn't answer", provisional))
            continue
        if not got.jobs:
            outcomes.append(Outcome(cand, "no jobs", provisional))
            continue
        # The feed names the employer where it can; the token title-cased is the fallback (as discovery).
        real = next((j.company.strip() for j in got.jobs if j.company.strip() and j.company.strip() != provisional.name), None)
        company = provisional.model_copy(update={"name": real or provisional.name})
        outcomes.append(Outcome(cand, "answered", company, jobs=len(got.jobs)))
    return outcomes


def write(session: Any, outcomes: list[Outcome], *, today: date) -> int:
    """Puts the answered boards into the shared table, and records every fetch. Returns how many were enabled."""
    answered = [o for o in outcomes if o.state == "answered"]
    enabled = 0
    for source in (watchlist.SOURCE_DISCOVERY, watchlist.SOURCE_MANUAL, watchlist.SOURCE_JOBS):
        boards = [o.company for o in answered if o.candidate.origin == source]
        if boards:
            watchlist.upsert_found(session, boards, titles=[], countries=[], today=today, source=source)
            enabled += len(boards)
        # 8 Dec (M33): known, not in service, until its vendor is switched on and a fetch confirms it.
        held = [o.company for o in outcomes if o.state == SWITCHED_OFF and o.candidate.origin == source]
        if held:
            watchlist.record_held(session, held, today=today, source=source)
    fetched = [o.company for o in outcomes if o.state in ("answered", "no jobs", "didn't answer", "paused")]
    if fetched:
        watchlist.record_feed(
            session,
            fetched,
            answered={o.candidate.key for o in answered},
            job_counts=Counter({o.candidate.key: o.jobs for o in answered}),
            skipped={o.candidate.key for o in outcomes if o.state == "paused"},
        )
    return enabled


def run(
    *,
    dry_run: bool,
    git_ref: str | None = DEFAULT_REF,
    scratch_url: str | None = None,
    sqlite_path: Path | None = None,
    today: date,
    redis: Any | None = None,
    url_limit: int = JOB_URL_LIMIT,
) -> Report:
    """The import. `git_ref=None` skips the git source, `scratch_url`/`sqlite_path` are the scratch sources.
    `url_limit` caps the link-only boards fetched (`hold_back`).

    Raises ValueError when a scratch URL names the live database, before anything is read from it."""
    if scratch_url:
        refuse_live(scratch_url)
    sources: list[tuple[SourceCount, list[Board]]] = []
    if git_ref:
        sources.append(from_git(git_ref))
    sources.append(from_live())
    if scratch_url:
        sources.append(from_scratch(scratch_url))
    if sqlite_path:
        sources.append(from_sqlite(sqlite_path))

    candidates, demo = merge(sources)
    with transaction() as session:
        in_service = watchlist.enabled_boards(session)
    report = Report(sources=[count for count, _ in sources], distinct=len(candidates), demo_left_out=demo, dry_run=dry_run)
    candidates, report.held_back = hold_back(candidates, in_service=in_service, limit=url_limit)
    report.outcomes = confirm_all(candidates, in_service=in_service, redis=redis)
    if not dry_run:
        with transaction() as session:
            report.written = write(session, report.outcomes, today=today)
    return report


def adopt_from_jobs(
    jobs: Iterable[Any],
    *,
    today: date,
    redis: Any | None = None,
    limit: int = JOB_URL_LIMIT,
    skip: Collection[str] = (),
    dry_run: bool = False,
    label: str = SOURCE_SAVED,
) -> Report:
    """The jobs source of `run`, over the given jobs (models or stored dicts): the boards they name,
    confirmed by a live fetch and written as `jobs` boards. For wherever search results are saved, so a
    job found on a Teamtailor board by a Google search seeds that board without waiting for an import.

    Bounded: at most `limit` boards are fetched a pass (`hold_back`, whatever named them, since a search
    can save hundreds of jobs on boards not yet in service), and boards in service are not fetched at
    all. Writes only the shared `companies` table, never an account's watches.

    9 Dec (M36): the boards most jobs name are fetched first (a tie keeps the order first named), so a
    bounded pass over a whole corpus tries the likeliest boards; `skip` holds boards a recent pass
    already fetched without confirming (`companies.recently_tried`), left alone; a `dry_run` reads and
    picks, and fetches and writes nothing (`Report.candidates` is what it would have fetched)."""
    datas = [j.model_dump(by_alias=True, mode="json") if hasattr(j, "model_dump") else j for j in jobs]
    read, boards = boards_from_jobs(datas)
    count = SourceCount(label, entries=read, boards=len(boards))
    candidates, demo = merge([(count, boards)])
    named = Counter(watchlist.board_key(b.vendor, b.token) for b in boards)
    fresh = sorted((c for c in candidates if c.key not in skip), key=lambda c: -named[c.key])
    with transaction() as session:
        in_service = watchlist.enabled_boards(session)
    report = Report(
        sources=[count],
        distinct=len(candidates),
        demo_left_out=demo,
        dry_run=dry_run,
        tried_recently=len(candidates) - len(fresh),
    )
    report.candidates, report.held_back = hold_back(fresh, in_service=in_service, limit=limit, links_only=False)
    if dry_run:
        return report
    report.outcomes = confirm_all(report.candidates, in_service=in_service, redis=redis)
    if any(o.state != "in service" for o in report.outcomes):
        with transaction() as session:
            report.written = write(session, report.outcomes, today=today)
    logfire.info(
        "Boards from saved jobs: {written} written from {distinct} named ({held} held back for the next pass)",
        written=report.written,
        distinct=report.distinct,
        held=report.held_back,
    )
    return report


def adopt_saved(*, today: date, redis: Any | None = None, limit: int = JOB_URL_LIMIT) -> Report:
    """`adopt_from_jobs` over every account's open jobs: one bounded call for a pass that already runs
    (the weekly discovery pass, say), rather than a scheduled job of its own."""
    return adopt_from_jobs(_open_jobs(), today=today, redis=redis, limit=limit)

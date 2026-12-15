"""The shared company watchlist (ATS-05, 30 Nov): what boards exist, and which accounts watch them.

Two tables (migration 0021). `companies` is global: one row per employer board (vendor and token),
fetched once however many accounts watch it, tagged once, and kept until its board stops answering.
`account_watches` is per account: the boards one account watches, and whether it pinned them.

The rules this module keeps:

* **Discovery adds and refreshes, and never deletes** (`upsert_found`). A board already known keeps
  its name, its first date and its tags; it is only put back in service if a live fetch has just
  confirmed it.
* **A board retires only after repeated failures** (`retire_after`): `retire_after_failures` fetches
  in a row that didn't answer. A manual or pinned board never retires, whatever its failures.
* **An account only adds its own watches** (`add_watches`, `adopt`). Nothing one account does changes
  another's watches, and a board's own row is changed only by a fetch or a confirmed find.
* **Industry is a label, never a filter.** `classify_pending` tags companies with a NACE section in one
  batched call; a tag the config doesn't list is dropped, and an untagged company is still watched.
  4 Dec (M15): the tag stays a NACE letter (the column holds one); `industries_of_jobs` reads it as
  the Job Type QA's industry ids through config/industries.yaml's mapping, for the ranking nudge.
"""

from collections import Counter
from collections.abc import Iterable
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..clock import iso, now_ms
from ..config import Company, nace_industries, nace_sections
from ..db.models import AccountWatchRow, CompanyRow
from ..db.session import account_of
from ..domain.role_family import OTHER, family_of
from ..errors import ApiError

# How a board came to the shared table, and how an account's watch came to be.
SOURCE_DISCOVERY = "discovery"
SOURCE_MANUAL = "manual"
SOURCE_IMPORT = "import"
SOURCE_MATCH = "match"  # an account adopting a board another account's search found
SOURCE_JOBS = "jobs"  # a board a stored job names (its own ATS identity), restored by `wera companies import`
# A hand-made row is never retired, whichever account it was made for.
HAND_MADE = (SOURCE_MANUAL, SOURCE_IMPORT)
# The boards `adopt` hands to accounts whose titles fit (8 Dec, M31).
ADOPTABLE = (SOURCE_DISCOVERY, SOURCE_JOBS, SOURCE_IMPORT)

# Classified in one call per discovery pass, so the pass costs one model call however many
# companies it found. Anything left over is picked up by the next pass.
CLASSIFY_BATCH = 40
# 8 Dec (M33): a board of a vendor `ats_vendors` holds back, recorded but not in service (`record_held`).
STATUS_HELD = "vendor switched off"


def board_key(vendor: str, token: str) -> str:
    return f"{vendor}:{token}"


def today_of(now: int) -> date:
    return datetime.fromtimestamp(now / 1000, tz=UTC).date()


def _families(titles: Iterable[str]) -> list[str]:
    """The role families the given titles fall in, in a stable order, without the catch-all."""
    found = sorted({family_of(t) for t in titles if t and t.strip()} - {OTHER})
    return found


def _merged(existing: list[Any] | None, new: Iterable[Any]) -> list[Any]:
    """Keeps what is there and adds what is new, in order, with no repeats."""
    out = list(existing or [])
    for item in new:
        if item not in out:
            out.append(item)
    return out


def enabled_boards(session: Session) -> set[str]:
    """The boards in service: discovery skips confirming these, since the daily run fetches them."""
    rows = session.execute(select(CompanyRow.vendor, CompanyRow.token).where(CompanyRow.enabled.is_(True))).all()
    return {board_key(vendor, token) for vendor, token in rows}


def _readable_vendors() -> list[str]:
    """The vendors whose boards WERA may read today: it has a reader for them, and `ats_vendors` doesn't
    switch them off (8 Dec). 14 Dec: so a board stored for a vendor since removed is never loaded."""
    from ..sources.ats_feeds import PARSERS, vendor_allowed

    return sorted(v for v in PARSERS if vendor_allowed(v))


def watched(session: Session) -> list[Company]:
    """The boards the session's account watches, enabled ones only (ATS-01).

    The account is the one the session works for, so the watches read are that account's alone. A board
    of a vendor `ats_vendors` holds back is left out (8 Dec, M33): it is not fetched, so it is not read.
    """
    rows = session.execute(
        select(CompanyRow, AccountWatchRow.pinned, AccountWatchRow.source)
        .join(
            AccountWatchRow,
            and_(AccountWatchRow.vendor == CompanyRow.vendor, AccountWatchRow.token == CompanyRow.token),
        )
        .where(CompanyRow.enabled.is_(True), CompanyRow.vendor.in_(_readable_vendors()))
        .order_by(CompanyRow.vendor, CompanyRow.token)
    ).all()
    return [
        Company(
            name=row.name,
            vendor=row.vendor,  # type: ignore[arg-type]
            token=row.token,
            discovered_on=row.discovered_on,
            matched=row.matched_title,
            pinned=bool(pinned),
        )
        for row, pinned, _source in rows
    ]


def upsert_found(
    session: Session,
    boards: list[Company],
    *,
    titles: list[str],
    countries: list[str],
    today: date,
    source: str = SOURCE_DISCOVERY,
) -> list[CompanyRow]:
    """Adds the boards a discovery pass confirmed, and refreshes the ones already known.

    Never deletes. A known board is put back in service and its failure count cleared, because a
    live fetch has just answered; its name, first date and matched title are kept as they were.
    """
    now = iso(now_ms())
    tags = [c.strip().upper() for c in countries if c and c.strip()]
    out: list[CompanyRow] = []
    for found in boards:
        families = _families([found.matched] if found.matched else titles)
        row = session.get(CompanyRow, (found.vendor, found.token))
        if row is None:
            row = CompanyRow(
                vendor=found.vendor,
                token=found.token,
                name=found.name,
                industry_code=None,
                industry_label=None,
                role_families=families,
                countries=_merged([], tags),
                matched_title=found.matched,
                discovered_on=found.discovered_on or today,
                source=source,
                enabled=True,
                terms_reviewed_on=None,
                last_checked_at=now,
                last_status="ok",
                last_job_count=None,
                consecutive_failures=0,
            )
            session.add(row)
        else:
            row.enabled = True
            row.consecutive_failures = 0
            row.last_checked_at = now
            row.last_status = "ok"
            row.role_families = _merged(row.role_families, families)
            row.countries = _merged(row.countries, tags)
            if not row.matched_title and found.matched:
                row.matched_title = found.matched
        out.append(row)
    session.flush()
    return out


def record_held(session: Session, boards: list[Company], *, today: date, source: str = SOURCE_JOBS) -> int:
    """8 Dec (M33): boards of a vendor `ats_vendors` holds back, kept so they are known when it may be read.

    Each is a row that is not in service (`enabled` false, `last_status` STATUS_HELD): never fetched,
    watched or adopted, and not confirmed, since confirming is a fetch. A board already in the table is left
    as it is. Once the vendor is switched on, the next pass that names the board fetches it to confirm it
    (`enabled_boards` doesn't hold it), and `upsert_found` puts it in service. Returns how many were added.
    """
    added = 0
    for board in boards:
        if session.get(CompanyRow, (board.vendor, board.token)) is not None:
            continue
        session.add(
            CompanyRow(
                vendor=board.vendor,
                token=board.token,
                name=board.name,
                industry_code=None,
                industry_label=None,
                role_families=_families([board.matched] if board.matched else []),
                countries=[],
                matched_title=board.matched,
                discovered_on=board.discovered_on or today,
                source=source,
                enabled=False,
                terms_reviewed_on=None,
                last_checked_at=None,
                last_status=STATUS_HELD,
                last_job_count=None,
                consecutive_failures=0,
            )
        )
        added += 1
    session.flush()
    return added


def record_tried(session: Session, tried: list[tuple[Company, str]], *, today: date, source: str = SOURCE_JOBS) -> int:
    """9 Dec (M36): boards a discovery pass fetched and couldn't confirm — `(board, state)`, the state
    "didn't answer" or "no jobs" — kept as rows not in service, so the next bounded pass tries new boards
    instead of the same dead links (`recently_tried`). Never fetched by the crawler, watched or adopted
    (each needs `enabled`). A board already in the table is left as it is (its fetch went through
    `record_check`). A later pass that names it after `discovery.retry_days` fetches it again, and if it
    answers then, `upsert_found` puts it in service. Returns how many were added."""
    now = iso(now_ms())
    added = 0
    for board, state in tried:
        if session.get(CompanyRow, (board.vendor, board.token)) is not None:
            continue
        session.add(
            CompanyRow(
                vendor=board.vendor,
                token=board.token,
                name=board.name,
                industry_code=None,
                industry_label=None,
                role_families=_families([board.matched] if board.matched else []),
                countries=[],
                matched_title=board.matched,
                discovered_on=board.discovered_on or today,
                source=source,
                enabled=False,
                terms_reviewed_on=None,
                last_checked_at=now,
                last_status=state[:32],
                last_job_count=0 if state == "no jobs" else None,
                consecutive_failures=0,
            )
        )
        added += 1
    session.flush()
    return added


def recently_tried(session: Session, *, days: int, now: int | None = None) -> set[str]:
    """9 Dec (M36): the boards not in service whose last fetch was within `days` (a pass's failed
    confirmation, or a retired board's last check): a discovery pass leaves them alone until then. A
    held board (STATUS_HELD) is never fetched, so it is not among them."""
    if days <= 0:
        return set()
    since = iso((now if now is not None else now_ms()) - days * 86_400_000)
    rows = session.execute(
        select(CompanyRow.vendor, CompanyRow.token).where(
            CompanyRow.enabled.is_(False),
            CompanyRow.last_checked_at.is_not(None),
            CompanyRow.last_checked_at >= since,
            or_(CompanyRow.last_status.is_(None), CompanyRow.last_status != STATUS_HELD),
        )
    ).all()
    return {board_key(vendor, token) for vendor, token in rows}


def add_watches(session: Session, boards: list[Company], *, cap: int, source: str, today: date) -> int:
    """Adds the session's account's watch on each board not already watched, up to `cap` discovered
    watches in all (`max_companies`). Returns how many were added. Other accounts are not touched."""
    account = account_of(session)
    existing = {(v, t) for v, t in session.execute(select(AccountWatchRow.vendor, AccountWatchRow.token)).all()}
    discovered = len(session.scalars(select(AccountWatchRow).where(AccountWatchRow.source.not_in(HAND_MADE))).all())
    room = max(cap - discovered, 0)
    added = 0
    for board in boards:
        if added >= room:
            break
        if (board.vendor, board.token) in existing:
            continue
        session.add(
            AccountWatchRow(
                user_id=account,
                vendor=board.vendor,
                token=board.token,
                pinned=False,
                added_on=today,
                source=source,
            )
        )
        existing.add((board.vendor, board.token))
        added += 1
    session.flush()
    return added


def adopt(session: Session, titles: list[str], *, cap: int, today: date) -> int:
    """Adds the session's account's watch on every discovered board that fits its titles.

    A board fits when its matched title is one of the account's, or it sits in one of the account's
    role families. Discovery runs once for everyone (`atsDiscoveredAt` is a platform key), so this is
    how a second account gets the boards the first account's search found, with no search of its own.
    """
    wanted = {t.strip().casefold() for t in titles if t and t.strip()}
    families = set(_families(titles))
    if not wanted:
        return 0
    # 8 Dec (M31): boards found from a stored job's own link (`jobs`) or an import too, not only by
    # discovery — they were in the table, fetched for closing jobs, and watched by nobody. 8 Dec (M33):
    # never a board of a vendor `ats_vendors` holds back.
    rows = session.scalars(
        select(CompanyRow).where(
            CompanyRow.enabled.is_(True), CompanyRow.source.in_(ADOPTABLE), CompanyRow.vendor.in_(_readable_vendors())
        )
    ).all()
    fitting = [
        r
        for r in sorted(rows, key=lambda r: r.discovered_on or date.min, reverse=True)
        if (r.matched_title or "").strip().casefold() in wanted or families & set(r.role_families or [])
    ]
    boards = [
        Company(name=r.name, vendor=r.vendor, token=r.token, discovered_on=r.discovered_on, matched=r.matched_title)  # type: ignore[arg-type]
        for r in fitting
    ]
    return add_watches(session, boards, cap=cap, source=SOURCE_MATCH, today=today)


def import_seed(session: Session, entries: list[Company], *, today: date) -> int:
    """Hand-pinned boards from `companies.yaml`, for the session's account (ATS-05).

    Only manual entries are imported: no `discovered_on`, or `pinned`. Those are a person's own
    decision, so their watch is manual and never retired. Idempotent, so it runs each watchlist
    pass. Returns how many watches were made or changed.
    """
    account = account_of(session)
    changed = 0
    for entry in entries:
        if entry.discovered_on is not None and not entry.pinned:
            continue
        row = session.get(CompanyRow, (entry.vendor, entry.token))
        if row is None:
            row = CompanyRow(
                vendor=entry.vendor,
                token=entry.token,
                name=entry.name,
                industry_code=None,
                industry_label=None,
                role_families=[],
                countries=[],
                matched_title=entry.matched,
                discovered_on=None,
                source=SOURCE_MANUAL,
                enabled=entry.enabled,
                terms_reviewed_on=None,
                last_checked_at=None,
                last_status=None,
                last_job_count=None,
                consecutive_failures=0,
            )
            session.add(row)
        elif not entry.enabled:
            # A person switching a board off in the file wins. Switching it on does not revive a board
            # that discovery or the retirement rule switched off: a board that failed is not fetched
            # again every run just because the file still lists it.
            row.enabled = False
        watch = session.get(AccountWatchRow, (account, entry.vendor, entry.token))
        if watch is None:
            session.add(
                AccountWatchRow(
                    user_id=account,
                    vendor=entry.vendor,
                    token=entry.token,
                    pinned=entry.pinned,
                    added_on=today,
                    source=SOURCE_MANUAL,
                )
            )
            changed += 1
        elif entry.pinned and not watch.pinned:
            watch.pinned = True
            changed += 1
    session.flush()
    return changed


def record_check(session: Session, vendor: str, token: str, ok: bool, job_count: int | None) -> None:
    """One fetch's result for a board: a success clears its failure run, a failure extends it."""
    row = session.get(CompanyRow, (vendor, token))
    if row is None:
        return
    now = iso(now_ms())
    # 8 Dec (M31): one failure a day at most. Every account's morning run checks the board, and three
    # of them in a row retired a board that was down for an hour. Now `retire_after_failures` means
    # failed checks on that many separate (UTC) days, with no success between.
    failed_today = row.last_status != "ok" and (row.last_checked_at or "")[:10] == now[:10]
    row.last_checked_at = now
    row.last_status = "ok" if ok else "didn't answer"
    if ok:
        row.last_job_count = job_count
        row.consecutive_failures = 0
    elif not failed_today:
        row.consecutive_failures = (row.consecutive_failures or 0) + 1


def record_feed(
    session: Session,
    boards: list[Company],
    *,
    answered: set[str],
    job_counts: Counter[str],
    skipped: set[str] | None = None,
) -> None:
    """`record_check` for every board in one fetch: `answered` is `FeedResult.answered`, and
    `job_counts` the open jobs each board's feed gave. A board in `skipped` (its vendor's breaker held it
    back, A5) is not counted as a failure: it was never asked."""
    held = skipped or set()
    for board in boards:
        key = board_key(board.vendor, board.token)
        if key in held:
            continue
        record_check(session, board.vendor, board.token, key in answered, job_counts.get(key, 0))


def retire_after(session: Session, failures: int) -> list[str]:
    """ATS-05: switches off the boards that failed on `failures` separate days in a row (`record_check`
    counts one a day), and returns them.

    A board is protected when it is hand-made, or when any account has pinned it or watches it by hand.
    `failures` of zero or less retires nothing. The protection reads every account's watches, so it runs
    unscoped.
    """
    if failures <= 0:
        return []
    protected = {
        (v, t)
        for v, t in session.execute(
            select(AccountWatchRow.vendor, AccountWatchRow.token)
            .where(or_(AccountWatchRow.pinned.is_(True), AccountWatchRow.source.in_(HAND_MADE)))
            .execution_options(all_accounts=True)
        ).all()
    }
    rows = session.scalars(
        select(CompanyRow).where(
            CompanyRow.enabled.is_(True),
            CompanyRow.consecutive_failures >= failures,
            CompanyRow.source.not_in(HAND_MADE),
        )
    ).all()
    retired: list[str] = []
    for row in rows:
        if (row.vendor, row.token) in protected:
            continue
        row.enabled = False
        retired.append(board_key(row.vendor, row.token))
    session.flush()
    return retired


def classify_pending(session: Session, *, limit: int = CLASSIFY_BATCH) -> int:
    """ATS-05: tags the enabled companies with no industry yet, in one batched model call.

    Only the company's name and the title it was found by are sent (both external text, so both
    untrusted). The answer's sections are checked against config/industries.yaml: a key that wasn't
    sent, or a letter the config doesn't list, is dropped and that company stays untagged. A refused
    key or a spent budget also leaves them untagged, for the next pass. Returns how many were tagged.
    """
    from ..llm.gateway import structured
    from ..llm.prompts import untrusted
    from ..schemas.llm_outputs import IndustryPickList

    sections = nace_sections()
    rows = session.scalars(
        select(CompanyRow)
        .where(CompanyRow.enabled.is_(True), CompanyRow.industry_code.is_(None))
        .order_by(CompanyRow.discovered_on.desc())
        .limit(limit)
    ).all()
    if not rows or not sections:
        return 0
    keyed = {board_key(r.vendor, r.token): r for r in rows}
    legend = "\n".join(f"{code}: {label}" for code, label in sections.items())
    listing = "\n".join(f"- key: {key} | name: {r.name} | job title: {r.matched_title or 'unknown'}" for key, r in keyed.items())
    text = f"Sections (letter: industry):\n{legend}\n\nCompanies:\n{listing}"
    try:
        out = structured(session, "company.industry", IndustryPickList, {"companies": untrusted("companies", text)}, context={})
    except ApiError:
        return 0
    tagged = 0
    for pick in out.picks:
        row = keyed.get(pick.key.strip())
        code = pick.section.strip().upper()
        if row is None or code not in sections:
            continue
        row.industry_code = code
        row.industry_label = sections[code]
        tagged += 1
    session.flush()
    return tagged


def industries_of_jobs(session: Session, jobs: Iterable[Any]) -> dict[str, list[str]]:
    """4 Dec (M15): each job's company's industry ids, by job id, in one query whatever the count.

    A job meets its company by its own ATS identity (vendor and board token, ATS-05's key) or, when
    it has none, by the company's name, any case. The tag is a NACE letter; it becomes the Job Type
    QA's ids through config/industries.yaml's mapping, so companies tagged before 4 Dec still match.
    An untagged company, or a job with no company found, is simply missing from the answer.
    """
    jobs = list(jobs)
    boards = {(j.ats.vendor, j.ats.board_token) for j in jobs if j.ats is not None}
    names = {j.company.strip().casefold() for j in jobs if j.company and j.company.strip()}
    if not boards and not names:
        return {}
    conditions = []
    if boards:
        conditions.append(and_(CompanyRow.vendor.in_({v for v, _ in boards}), CompanyRow.token.in_({t for _, t in boards})))
    if names:
        conditions.append(func.lower(CompanyRow.name).in_(names))
    rows = session.execute(
        select(CompanyRow.vendor, CompanyRow.token, CompanyRow.name, CompanyRow.industry_code).where(
            CompanyRow.industry_code.is_not(None), or_(*conditions)
        )
    ).all()
    mapping = nace_industries()
    by_board = {(r.vendor, r.token): mapping.get(r.industry_code, []) for r in rows}
    by_name: dict[str, list[str]] = {}
    for r in rows:
        by_name.setdefault(r.name.strip().casefold(), []).extend(mapping.get(r.industry_code, []))
    out: dict[str, list[str]] = {}
    for j in jobs:
        found = by_board.get((j.ats.vendor, j.ats.board_token)) if j.ats is not None else None
        if found is None:
            found = by_name.get(j.company.strip().casefold()) if j.company else None
        if found:
            out[j.id] = list(dict.fromkeys(found))
    return out

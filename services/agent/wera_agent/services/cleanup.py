"""13 Dec (M37): clean-up after the corpus — old hidden rows pruned, and saved jobs tied to their postings.

**`wera jobs prune-hidden`.** Before M34 every posting a watchlist read was saved as each account's own
row, most of them hidden: ~3,500 an account, 11,207 hidden rows on the real database on 10 Dec. The
corpus now keeps those postings once for everyone, so an account's old hidden rows are dead weight.
A hidden row is deleted only when all of these hold, and otherwise kept with its reason counted:

* it is older than the window: first saved, and last seen by a search, before it;
* it is not a near miss (Upskills and the hidden list read those);
* nobody touched it: never opened (`seenAt`), snoozed, pasted over, decided on (any decision, an
  unhide included), applied to, or read for Upskills (`job_signals`);
* it has no score worth keeping: a fit report at or above the fit bar (`surface.min_fit`) keeps it.

A fit report goes with its job (the foreign key cascades, and it is deleted first anyway).

**`wera jobs backfill-postings`.** M34 puts `posting_id` on what the matcher saves; jobs saved before
it have none. A job whose dedupe key is a posting's key is that posting (`dedupe.key_for` makes both),
so the id is set by key, in one statement per account.
"""

from collections import Counter
from dataclasses import dataclass, field

import logfire
from sqlalchemy import delete, exists, func, select, update

from ..clock import iso, now_ms
from ..config import wera
from ..db.light import light_field
from ..db.models import ApplicationRow, DecisionRow, FitReportRow, JobRow, JobSignalRow, PostingRow
from ..db.session import transaction
from ..domain import filters

DAY_MS = 24 * 3_600_000
# Rows read or deleted per `IN (…)`.
CHUNK = 500

# Why a hidden row is kept, in the order asked.
NEAR_MISS = "a near miss"
SEEN_SINCE = "seen by a search inside the window"
TOUCHED = "opened, snoozed or pasted over"
APPLIED = "applied to"
DECIDED = "decided on"
SIGNAL = "read for Upskills"
SCORED = "scored at or above the fit bar"


@dataclass
class Pruned:
    """What a prune did (or, dry, would do), over every account it read."""

    accounts: int = 0
    considered: int = 0  # hidden rows older than the window
    deleted: Counter[str] = field(default_factory=Counter)  # by what hid them
    kept: Counter[str] = field(default_factory=Counter)  # by why they stay


def _accounts(account: str | None, where) -> list[str]:  # noqa: ANN001 — a SQL expression
    if account is not None:
        return [account]
    with transaction() as session:
        return list(session.scalars(select(JobRow.user_id).where(where).distinct().execution_options(all_accounts=True)))


def _hid_by(reason: str | None) -> str:
    """What hid a row, short enough to count by: the reason's lead, or "scored under the bar"."""
    text = (reason or "").strip()
    if not text:
        return "no reason recorded"
    if text.startswith(filters.FIT_BELOW):
        return "scored under the bar"
    for stop in (":", "(", ",", " — "):
        text = text.split(stop, 1)[0]
    return text.strip()[:48] or "no reason recorded"


def _in(session, column, ids: list[str]) -> set[str]:  # noqa: ANN001
    found: set[str] = set()
    for start in range(0, len(ids), CHUNK):
        found |= {v for v in session.scalars(select(column).where(column.in_(ids[start : start + CHUNK]))) if v}
    return found


def prune_hidden(*, older_than_days: int, apply: bool, account: str | None = None, now: int | None = None) -> Pruned:
    """Deletes (with `apply`) each account's hidden rows that nobody needs (see the module's docstring);
    without it, only counts them. One transaction per account."""
    from .store import Store

    at = now if now is not None else now_ms()
    cutoff = iso(at - older_than_days * DAY_MS)
    bar = wera().surface.min_fit
    out = Pruned()
    for owner in _accounts(account, JobRow.status == "hidden"):
        out.accounts += 1
        with transaction(owner) as session:
            reason, last_seen = light_field(session, "hiddenReason"), light_field(session, "lastSeen")
            seen_at, pasted = light_field(session, "seenAt"), light_field(session, "descriptionSource")
            rows = session.execute(
                select(JobRow.id, reason, last_seen, seen_at, JobRow.snoozed_until, pasted).where(
                    JobRow.status == "hidden", JobRow.first_seen < cutoff
                )
            ).all()
            out.considered += len(rows)
            ids = [r[0] for r in rows]
            applied = _in(session, ApplicationRow.job_id, ids)
            decided = _in(session, DecisionRow.job_id, ids)
            signals = _in(session, JobSignalRow.job_id, ids)
            scored = _in(session, FitReportRow.job_id, ids)
            doomed: list[str] = []
            by: dict[str, str] = {}
            for job_id, why, seen, opened, snoozed, source in rows:
                if (why or "").startswith(filters.NEAR_MISS):
                    out.kept[NEAR_MISS] += 1
                elif seen and seen >= cutoff:
                    out.kept[SEEN_SINCE] += 1
                elif opened or snoozed or source == "pasted":
                    out.kept[TOUCHED] += 1
                elif job_id in applied:
                    out.kept[APPLIED] += 1
                elif job_id in decided:
                    out.kept[DECIDED] += 1
                elif job_id in signals:
                    out.kept[SIGNAL] += 1
                else:
                    doomed.append(job_id)
                    by[job_id] = _hid_by(why)
            # A score is kept when it clears the bar today (with the bar off, every score does). A row
            # the bar itself hid is under it by its own reason; the rest are worked out.
            store = Store(session, at)
            for job_id in [j for j in doomed if j in scored and by[j] != "scored under the bar"]:
                row = session.get(JobRow, (owner, job_id))
                if row is not None and (not bar or store.scored(store._job(row)).fit.total >= bar):
                    out.kept[SCORED] += 1
                    doomed.remove(job_id)
            out.deleted.update(by[j] for j in doomed)
            if apply and doomed:
                for start in range(0, len(doomed), CHUNK):
                    chunk = doomed[start : start + CHUNK]
                    session.execute(delete(FitReportRow).where(FitReportRow.user_id == owner, FitReportRow.job_id.in_(chunk)))
                    session.execute(
                        delete(JobRow).where(JobRow.user_id == owner, JobRow.status == "hidden", JobRow.id.in_(chunk))
                    )
    logfire.info(
        "Hidden rows older than {days} days: {deleted} {verb}, {kept} kept",
        days=older_than_days,
        deleted=sum(out.deleted.values()),
        verb="deleted" if apply else "would be deleted",
        kept=sum(out.kept.values()),
        deleted_by=dict(out.deleted),
        kept_by=dict(out.kept),
    )
    return out


@dataclass
class Backfilled:
    """Jobs given their posting's id (or, dry, that would be), by account."""

    by_account: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.by_account.values())


def backfill_postings(*, apply: bool, account: str | None = None) -> Backfilled:
    """Sets `jobs.posting_id` (with `apply`) for each account's jobs without one whose dedupe key is a
    corpus posting's key; without it, only counts them. One statement per account."""
    matches = exists().where(PostingRow.key == JobRow.dedupe_key)
    out = Backfilled()
    for owner in _accounts(account, JobRow.posting_id.is_(None)):
        with transaction(owner) as session:
            unset = (JobRow.user_id == owner, JobRow.posting_id.is_(None), matches)
            count = int(session.scalar(select(func.count()).select_from(JobRow).where(*unset)) or 0)
            if apply and count:
                posting = select(PostingRow.id).where(PostingRow.key == JobRow.dedupe_key).scalar_subquery()
                session.execute(
                    update(JobRow).where(*unset).values(posting_id=posting).execution_options(synchronize_session=False)
                )
        if count:
            out.by_account[owner] = count
    logfire.info(
        "Posting ids {verb} for {total} job(s) in {accounts} account(s)",
        verb="set" if apply else "to set",
        total=out.total,
        accounts=len(out.by_account),
    )
    return out

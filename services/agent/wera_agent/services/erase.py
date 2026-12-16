"""15 Dec (M43): an account erased, or exported, whole (UK GDPR articles 15, 17 and 20).

**Erase** (`erase_account`, `DELETE /account`). In one transaction, for the account:

* every table in `ACCOUNT_OWNED` (`db/session.py`), children before parents (`Base.metadata`'s order),
  so the foreign keys between jobs, fit reports, applications and documents never stop a delete;
* its `kv` rows (`kv` is not in `ACCOUNT_OWNED`: it also holds the platform's id counter, under
  `PLATFORM`, which is never touched here);
* its rows in the global tables that name an account in an `account` column (`ACCOUNT_COLUMN`, found from
  the schema): `provider_calls_daily` (what it asked each provider a day), `match_queue` (its place in the
  matcher's queue) and, since M44, `job_runs` (its scheduled passes);
* its `users` row;
* `admin_audit` (M42, migration 0031), when the table is there: the account's id is replaced with
  `erased` wherever it is the actor or the target, and one row records the erasure (counts only);
* the Supabase sign-in (`auth.users`), when the database is Supabase's. The agent's database role holds
  DELETE on `auth.users` (checked on Wera Flow, 15 Dec), so the web app never holds the service-role key
  (SEC-04); Supabase's own foreign keys take the sessions, identities and MFA factors with it.

Then, outside the transaction, what is kept elsewhere:

* the application graph's checkpoints (`graphs/application.py`, thread `job:{account}:{job_id}`), one
  thread per job the account had (jobs, applications and decisions are read before the delete);
* the scheduled search job (`scheduled-search:{account}`), switched off;
* the Redis keys that carry the account or one of its runs (`REDIS_KEYS` below).

**Files.** No account writes a file to disk: CVs, letters and packs are rows (`master_cv`,
`master_letter`, `documents`), and PDFs are rendered on request (`export/cv_pdf.py`). The data
directory holds only the database backups (`data/backups`, 14 days, `db/backup.py`), eval reports and
logs. So there are no files to delete; a backup holding the account ages out in 14 days.

**Export** (`export_zip`, `GET /account/export`): one JSON file per `ACCOUNT_OWNED` table, plus `users`,
`kv` and the `ACCOUNT_COLUMN` tables, each holding only the account's rows, in a zip.

The local account (self-hosted WERA) is refused: erasing it would erase the install.
"""

import asyncio
import base64
import io
import json
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

import logfire
from sqlalchemy import MetaData, Table, delete, insert, inspect, select, text, update
from sqlalchemy.orm import Session

from ..clock import iso, now_ms
from ..db.models import (
    ApplicationRow,
    Base,
    DecisionRow,
    JobRow,
    KvRow,
    UserRow,
)
from ..db.session import ACCOUNT_OWNED, transaction
from ..errors import ApiError
from ..tenancy import LOCAL, PLATFORM

# What the account's id becomes in `admin_audit`, where a row has to stay but the person must not.
ERASED = "erased"

# 15 Dec (M43): every Redis key that carries an account, or one of its runs. Grepped on 15 Dec across
# `sources/`, `crawler/`, `services/`, `graphs/`, `api/` and `nodes/`. A new key that names an account
# goes here, and in `_erase_redis`.
#
#   wera-meter:account:{provider}:{day}:{account}  string  the account's calls of the day (provider_guard)
#   wera-meter:active:{provider}:{day}             set     member: the account (provider_guard)
#   wera-meter:pooled:{provider}:{day}             set     member: the account, for a pooled guard
#   wera-meter:refused:{day}                       hash    field: {provider}|{account}|{daily|account|month}
#   wera-meter:month:{provider}:{month}:{account}  string  the account's calls of the month, under a plan's
#                                                          cap (M47, provider_guard `month_caps`)
#   wera:person:{run_id}                           string  the searcher's IP and browser, an hour (feeds)
#   wera:hunt:{run_id}                             set     the postings a run has found, a day (hunt)
#   wera:rl:agent:{account}:{minute}               string  the agent's request limit (M42, `ratelimit.py`)
#   wera:rl:{start|api}:account:{account}:{window} string  the web app's limits (M42, `lib/server/ratelimit.ts`,
#                                                          @upstash/ratelimit), when it shares this Redis
#
# Keys that name no account and hold nothing about a person are left: the shared pools and plans
# (`wera:pool:*`, `wera:queued:*`, `wera:seq:*`, `wera:tiers:*`, `wera:postings:*`, `wera:read:me-*`,
# which are keyed by industry and profile fingerprint, not by account), the provider answers and locks
# (`wera:answer:*`, `wera:lock:*`), the query memory (`wera:asked:*`), the robots verdicts, the board
# cache (`ats:*`), the crawler's buckets (`wera-meter:crawl:*`) and the embedding cache (`wera:emb:*`,
# keyed by a hash of the text, with a TTL).
REDIS_KEYS = (
    "wera-meter:account:{provider}:{day}:{account}",
    "wera-meter:active:{provider}:{day}",
    "wera-meter:pooled:{provider}:{day}",
    "wera-meter:refused:{day}",
    "wera-meter:month:{provider}:{month}:{account}",
    "wera:person:{run_id}",
    "wera:hunt:{run_id}",
    "wera:rl:agent:{account}:{minute}",
    "wera:rl:{kind}:account:{account}:{window}",
)
METER = "wera-meter:"
PERSON = "wera:person:"
HUNT = "wera:hunt:"

# The global tables that name an account in an `account` column rather than `user_id`.
# Read from the schema, so a table added later with an `account` column is erased and exported too.
ACCOUNT_COLUMN = tuple(table for table in Base.metadata.sorted_tables if "account" in table.c)


@dataclass
class Erased:
    account: str
    # Rows deleted, by table.
    rows: dict[str, int] = field(default_factory=dict)
    redis_keys: int = 0
    threads: int = 0
    auth_user: bool = False
    audit_rows: int = 0
    # Each job id the account had, for its graph threads.
    job_ids: list[str] = field(default_factory=list)


def refuse_local(account: str) -> None:
    if account in (LOCAL, PLATFORM):
        raise ApiError(
            409,
            "LOCAL_ACCOUNT",
            "This is the self-hosted install's own account. Delete its data by deleting the database instead.",
        )


def _owned_tables_in_delete_order() -> list[Table]:
    """`ACCOUNT_OWNED`'s tables, each after every table that refers to it."""
    owned = {model.__table__ for model in ACCOUNT_OWNED}
    return [table for table in reversed(Base.metadata.sorted_tables) if table in owned]


def _has_table(session: Session, name: str, schema: str | None = None) -> bool:
    return inspect(session.connection()).has_table(name, schema=schema)


def erase_account(account: str, *, redis: Any | None = None, delete_auth_user: bool = True) -> Erased:
    """Delete everything WERA keeps for `account`. Returns what went. `redis` is anything speaking
    redis-py (tests use fakeredis); None connects to the configured one, and skips Redis if it can't."""
    refuse_local(account)
    out = Erased(account=account)
    with logfire.span("erase account"), transaction(account) as session:
        everyone = {"all_accounts": True}
        job_ids: set[str] = set()
        for column in (JobRow.id, ApplicationRow.job_id, DecisionRow.job_id):
            job_ids.update(session.scalars(select(column).where(column.class_.user_id == account).execution_options(**everyone)))
        out.job_ids = sorted(job_ids)
        run_ids = _run_ids(session, account)

        for table in _owned_tables_in_delete_order():
            gone = session.execute(delete(table).where(table.c.user_id == account).execution_options(**everyone))
            out.rows[table.name] = gone.rowcount or 0
        out.rows["kv"] = (
            session.execute(delete(KvRow).where(KvRow.user_id == account).execution_options(**everyone)).rowcount or 0
        )
        for table in ACCOUNT_COLUMN:
            out.rows[table.name] = session.execute(delete(table).where(table.c.account == account)).rowcount or 0
        out.rows["users"] = session.execute(delete(UserRow).where(UserRow.id == account)).rowcount or 0
        out.audit_rows = _anonymise_audit(session, account, out)
        if delete_auth_user:
            out.auth_user = _delete_auth_user(session, account)

    out.threads = _erase_threads(account, out.job_ids)
    _unschedule(account)
    out.redis_keys = _erase_redis(redis, account, run_ids)
    logfire.info(
        "Erased an account: {rows} rows, {keys} Redis keys, {threads} graph threads",
        rows=sum(out.rows.values()),
        keys=out.redis_keys,
        threads=out.threads,
    )
    return out


def _run_ids(session: Session, account: str) -> list[str]:
    from ..db.models import IntakeRunRow

    query = select(IntakeRunRow.id).where(IntakeRunRow.user_id == account).execution_options(all_accounts=True)
    return list(session.scalars(query))


def _anonymise_audit(session: Session, account: str, out: Erased) -> int:
    """M42's `admin_audit`, when it exists: the account's id replaced, and the erasure recorded."""
    if not _has_table(session, "admin_audit"):
        return 0
    # Reflected rather than imported, so this works before and after M42's model lands.
    audit = Table("admin_audit", MetaData(), autoload_with=session.connection())
    changed = session.execute(update(audit).where(audit.c.actor == account).values(actor=ERASED)).rowcount or 0
    changed += session.execute(update(audit).where(audit.c.target == account).values(target=ERASED)).rowcount or 0
    # Counts only: the erasure is on record, and nothing in the row says whose it was.
    session.execute(
        insert(audit).values(
            at=iso(now_ms()), actor=ERASED, action="account.erased", target=None, detail={"rows": sum(out.rows.values())}
        )
    )
    return changed


def _delete_auth_user(session: Session, account: str) -> bool:
    """The Supabase sign-in, when this database is Supabase's (`auth.users` exists). A Supabase user id
    is a UUID; an account id that isn't one has no sign-in to delete."""
    if session.get_bind().dialect.name != "postgresql" or not _has_table(session, "users", schema="auth"):
        return False
    import uuid

    try:
        uuid.UUID(account)
    except ValueError:
        return False
    gone = session.execute(text("delete from auth.users where id = cast(:id as uuid)"), {"id": account})
    return bool(gone.rowcount)


def _erase_threads(account: str, job_ids: Iterable[str]) -> int:
    """The application graph's checkpoints for each of the account's jobs."""
    ids = [f"job:{account}:{job_id}" for job_id in job_ids]
    if not ids:
        return 0

    async def run() -> int:
        from ..graphs.checkpointer import checkpointer

        async with checkpointer() as saver:
            for thread in ids:
                await saver.adelete_thread(thread)
        return len(ids)

    try:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(run())
        # Called from inside an event loop (an async route): run it on a thread of its own.
        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, run()).result()
    except Exception:  # noqa: BLE001 — the rows are gone; a thread left over holds no row to load
        logfire.exception("Couldn't delete an erased account's graph threads")
        return 0


def _unschedule(account: str) -> None:
    try:
        from ..api import scheduler

        scheduler.apply_search_schedule({"enabled": False}, account=account)
    except Exception:  # noqa: BLE001 — with no settings row, the next reconcile has nothing to schedule
        logfire.exception("Couldn't remove an erased account's scheduled search")


def _connect_redis() -> Any | None:
    from ..sources import targets

    try:
        return targets.connect()
    except ApiError:  # demo mode, or Redis down: every key below has a TTL of three days or less
        logfire.warn("Redis wasn't reachable; an erased account's meters will expire on their own")
        return None


def _erase_redis(redis: Any | None, account: str, run_ids: list[str]) -> int:
    """`REDIS_KEYS`, for the account and its runs. Returns how many keys or entries went."""
    client = redis if redis is not None else _connect_redis()
    if client is None:
        return 0
    removed = 0
    try:
        mine = list(client.scan_iter(match=f"{METER}account:*:{account}"))
        mine += client.scan_iter(match=f"{METER}month:*:{account}")  # 15 Dec (M47): the plan's month
        if mine:
            removed += int(client.delete(*mine))
        for pattern in (f"{METER}active:*", f"{METER}pooled:*"):
            for key in client.scan_iter(match=pattern):
                removed += int(client.srem(key, account) or 0)
        for key in client.scan_iter(match=f"{METER}refused:*"):
            fields = [name for name in client.hkeys(key) if _refusal_owner(name) == account]
            if fields:
                removed += int(client.hdel(key, *fields))
        limits = [
            *client.scan_iter(match=f"wera:rl:agent:{account}:*"),
            *client.scan_iter(match=f"wera:rl:*:account:{account}:*"),
        ]
        if limits:
            removed += int(client.delete(*limits))
        per_run = [f"{prefix}{run_id}" for run_id in run_ids for prefix in (PERSON, HUNT)]
        if per_run:
            removed += int(client.delete(*per_run))
    except Exception:  # noqa: BLE001 — the rows are gone; the meters expire within three days
        logfire.exception("Couldn't delete an erased account's Redis keys")
    return removed


def _refusal_owner(name: Any) -> str | None:
    parts = (name.decode() if isinstance(name, bytes) else str(name)).split("|")
    return parts[1] if len(parts) == 3 else None


# ---- export ----


def _plain(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, bytes):
        return base64.b64encode(value).decode()
    return value


def _rows(session: Session, table: Table, where: Any) -> list[dict[str, Any]]:
    result = session.execute(select(table).where(where).execution_options(all_accounts=True))
    return [{key: _plain(value) for key, value in row._mapping.items()} for row in result]


README = """Your data from WERA, as it was when you downloaded it.

Each .json file is one table, holding only your rows. Your CVs are in master_cv.json (every saved
version), your cover letter in master_letter.json, and each pack's tailored CV, cover letter and ATS
report in documents.json. Jobs are in jobs.json, their scores in fit_reports.json, your applications in
applications.json and your decisions in decisions.json. llm_calls.json lists each AI model call made
for you (the model, tokens and cost: never the text sent). users.json is your account.

To delete your account and all of this, use Settings, then "Delete my account".
"""


def export_tables(account: str) -> dict[str, list[dict[str, Any]]]:
    """Every row WERA keeps for `account`, by table name."""
    if account == PLATFORM:
        raise ApiError(400, "BAD_ACCOUNT", "That account can't be exported.")
    out: dict[str, list[dict[str, Any]]] = {}
    with transaction(account) as session:
        for model in ACCOUNT_OWNED:
            table = model.__table__
            out[table.name] = _rows(session, table, table.c.user_id == account)
        out["kv"] = _rows(session, KvRow.__table__, KvRow.__table__.c.user_id == account)
        for table in ACCOUNT_COLUMN:
            out[table.name] = _rows(session, table, table.c.account == account)
        out["users"] = _rows(session, UserRow.__table__, UserRow.__table__.c.id == account)
    return out


def export_zip(account: str) -> bytes:
    """`export_tables` as a zip: one `<table>.json` each, and a README."""
    tables = export_tables(account)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", README)
        for name, rows in tables.items():
            archive.writestr(f"{name}.json", json.dumps(rows, indent=2, ensure_ascii=False, default=str))
    return buffer.getvalue()

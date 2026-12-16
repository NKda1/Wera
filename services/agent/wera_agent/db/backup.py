"""Nightly backups of the Postgres database (REL-05).

On SQLite a backup was copying a file. On Postgres the data lives in the server's own directory,
so a copy of it is something WERA has to make: `pg_dump` in its custom format, which `pg_restore`
can bring back whole or table by table. One a day, the last fourteen kept, in `data/backups/`.

`pg_dump` is the server's own tool rather than a Python reimplementation, because a backup is the
one thing that must be restorable by someone who has never seen this code. The password goes in
the environment (`PGPASSWORD`), never on the command line, where `ps` would show it.

To restore into an empty database:

    createdb wera_restored
    pg_restore --dbname=wera_restored --no-owner data/backups/wera-20261112-0300.dump

The postings corpus (M32) comes back empty — its schema is dumped, not its rows — and the crawler
fills it again from the boards.

15 Dec (M48): a dump on the host's own disk is lost with the host. Each night's dump is also copied
to S3 (`upload`) at `s3://$WERA_BACKUP_BUCKET/$WERA_BACKUP_PREFIX/YYYY-MM-DD.dump`, encrypted at rest
(SSE-S3); the bucket's lifecycle rule, not this code, expires copies after 14 days. Without a bucket
the upload is recorded as `skipped` in `job_runs` (job `backup-upload`). `wera backup list` shows both
copies and `wera backup restore` brings one back into another database (`restore`); the drill is in
docs/wiki/Runbooks.md.
"""

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import logfire
from sqlalchemy.engine import URL, make_url

from ..settings import get_settings

KEEP_DAYS = 14
PREFIX = "wera-"
SUFFIX = ".dump"
# 8 Dec (M32): tables dumped as their schema only. The postings corpus is every board's postings, read
# again by the crawler within a day or two, and soon the biggest table by far: a restore that brings
# it back empty loses nothing anyone wrote.
SCHEMA_ONLY = ("public.postings",)


class BackupFailed(Exception):
    """`pg_dump` couldn't run or didn't finish: why, in words."""


def backup_dir() -> Path:
    return get_settings().data_dir / "backups"


def backup(now: datetime | None = None) -> Path:
    """Dump the configured database to `data/backups/`, prune old dumps, return the new file."""
    url = make_url(get_settings().db_url)
    if url.get_backend_name() != "postgresql":
        raise BackupFailed("Backups are for the Postgres database; DATABASE_URL isn't one.")
    pg_dump = shutil.which("pg_dump")
    if pg_dump is None:
        raise BackupFailed("pg_dump isn't on PATH. It comes with Postgres (brew install postgresql@17).")

    when = (now or datetime.now()).astimezone()
    folder = backup_dir()
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{PREFIX}{when:%Y%m%d-%H%M}{SUFFIX}"
    partial = out.with_suffix(".partial")

    env = {**os.environ}
    if url.password:
        env["PGPASSWORD"] = url.password
    command = [pg_dump, "--format=custom", "--no-owner", f"--file={partial}"]
    command += [f"--exclude-table-data={table}" for table in SCHEMA_ONLY]
    command += [f"--host={url.host or 'localhost'}", f"--port={url.port or 5432}"]
    if url.username:
        command.append(f"--username={url.username}")
    command.append(url.database or "wera")

    with logfire.span("database backup", database=url.database):
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=600, check=False)  # noqa: S603
        if result.returncode != 0:
            partial.unlink(missing_ok=True)
            raise BackupFailed(f"pg_dump failed: {result.stderr.strip()[:400]}")
        # Renamed only once it is complete, so a dump cut off halfway never looks like a backup.
        partial.rename(out)
        removed = prune(when)
        logfire.info(
            "Backed up {database} to {file} ({size} bytes); removed {removed} old backup(s)",
            database=url.database,
            file=out.name,
            size=out.stat().st_size,
            removed=removed,
        )
    return out


def prune(now: datetime) -> int:
    """Delete dumps older than `KEEP_DAYS`. Only WERA's own files: anything else is left alone."""
    cutoff = now - timedelta(days=KEEP_DAYS)
    removed = 0
    for file in backup_dir().glob(f"{PREFIX}*{SUFFIX}"):
        try:
            made = datetime.strptime(file.name.removeprefix(PREFIX).removesuffix(SUFFIX), "%Y%m%d-%H%M").astimezone()
        except ValueError:
            continue
        if made < cutoff:
            file.unlink(missing_ok=True)
            removed += 1
    return removed


# ---- off the host (15 Dec, M48) ------------------------------------------------------------------

UPLOAD_JOB = "backup-upload"
# SSE-S3: S3's own keys. A bucket with a KMS default key still applies it on top.
SERVER_SIDE_ENCRYPTION = "AES256"
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class Bucket:
    name: str
    prefix: str
    region: str | None

    def key(self, day: date) -> str:
        return f"{self.prefix}/{day:%Y-%m-%d}{SUFFIX}" if self.prefix else f"{day:%Y-%m-%d}{SUFFIX}"


def bucket() -> Bucket | None:
    """The S3 bucket the dumps go to, or None when `WERA_BACKUP_BUCKET` isn't set."""
    env = get_settings()
    name = (env.wera_backup_bucket or "").strip()
    if not name:
        return None
    region = (env.wera_backup_region or "").strip() or None
    return Bucket(name=name, prefix=(env.wera_backup_prefix or "").strip().strip("/"), region=region)


def _s3_client(where: Bucket) -> Any:
    """boto3's S3 client, credentials from its own chain. A seam: the tests swap in a fake."""
    import boto3

    return boto3.client("s3", region_name=where.region)


def dump_day(path: Path) -> date:
    """The day a dump was taken, from its name (`wera-20261214-0300.dump`), else its file time."""
    try:
        return datetime.strptime(path.name.removeprefix(PREFIX)[:8], "%Y%m%d").date()
    except ValueError:
        return datetime.fromtimestamp(path.stat().st_mtime).date()


def upload(path: Path, *, client: Any | None = None) -> str | None:
    """Copy one dump to S3, encrypted at rest. The key it went to, or None without a bucket.
    Raises `BackupFailed` when S3 refuses it."""
    where = bucket()
    if where is None:
        return None
    key = where.key(dump_day(path))
    s3 = client or _s3_client(where)
    with logfire.span("backup upload", bucket=where.name, key=key):
        try:
            s3.upload_file(str(path), where.name, key, ExtraArgs={"ServerSideEncryption": SERVER_SIDE_ENCRYPTION})
        except Exception as exc:  # noqa: BLE001 — boto3's errors are many classes; the message is what helps
            raise BackupFailed(f"Upload to s3://{where.name}/{key} failed: {type(exc).__name__}: {exc}") from exc
    logfire.info("Uploaded {file} to s3://{bucket}/{key}", file=path.name, bucket=where.name, key=key)
    return key


def nightly(now: datetime | None = None) -> Path:
    """The scheduled job (`api.scheduler._backup`): dump, then copy the dump off the host.

    The upload gets its own `job_runs` row (`backup-upload`: ok, skipped without a bucket, or failed),
    and a failed upload fails the backup job too, so the admins get its alert. The dump on the host is
    kept either way."""
    from ..services import job_runs

    out = backup(now) if now is not None else backup()
    run = job_runs.current()
    started = datetime.now().astimezone().isoformat()
    try:
        key = upload(out)
    except BackupFailed as failed:
        if run is not None:
            job_runs.record(UPLOAD_JOB, status=job_runs.FAILED, started_at=started, error=str(failed))
        raise
    if run is not None:
        if key is None:
            reason = "WERA_BACKUP_BUCKET isn't set: the dump stays on this host only"
            run.detail["upload"] = "skipped"
            job_runs.record(UPLOAD_JOB, status=job_runs.SKIPPED, started_at=started, detail={"reason": reason})
        else:
            run.detail["upload"] = key
            job_runs.record(UPLOAD_JOB, status=job_runs.OK, started_at=started, detail={"key": key})
    return out


@dataclass(frozen=True)
class Copy:
    """One backup, on this host or in S3."""

    where: str  # "local" or "s3"
    name: str  # the file's path, or the S3 key
    size: int
    made: str


def listing(*, client: Any | None = None) -> list[Copy]:
    """Every backup: this host's dumps, then the bucket's (when there is one), newest first in each."""
    found: list[Copy] = []
    folder = backup_dir()
    if folder.exists():
        for file in sorted(folder.glob(f"{PREFIX}*{SUFFIX}"), reverse=True):
            stat = file.stat()
            made = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="minutes")
            found.append(Copy("local", str(file), stat.st_size, made))
    where = bucket()
    if where is not None:
        s3 = client or _s3_client(where)
        objects: list[dict[str, Any]] = []
        for page in s3.get_paginator("list_objects_v2").paginate(
            Bucket=where.name, Prefix=f"{where.prefix}/" if where.prefix else ""
        ):
            objects += [item for item in page.get("Contents", []) if str(item["Key"]).endswith(SUFFIX)]
        for item in sorted(objects, key=lambda one: str(one["Key"]), reverse=True):
            modified = item.get("LastModified")
            made = modified.isoformat(timespec="minutes") if hasattr(modified, "isoformat") else str(modified or "")
            found.append(Copy("s3", str(item["Key"]), int(item.get("Size") or 0), made))
    return found


def same_database(one: str, other: str) -> bool:
    """Whether two Postgres URLs name the same database: host, port, database and user, whatever the
    driver, password or query string say."""
    try:
        a, b = make_url(one), make_url(other)
    except Exception:  # noqa: BLE001 — an unparsable URL is compared as text
        return one.strip() == other.strip()

    def parts(url: Any) -> tuple[str, int, str, str]:
        return ((url.host or "localhost").lower(), url.port or 5432, url.database or "", url.username or "")

    return parts(a) == parts(b)


def live_urls() -> list[str]:
    """The URLs this install's app writes to: a restore must never land on one by accident."""
    env = get_settings()
    return [url for url in {env.db_url, env.database_url or "", os.environ.get("DATABASE_URL", "")} if url]


def fetch(source: str, *, client: Any | None = None) -> Path:
    """The dump to restore, as a local file: a path on this host, an S3 key (`wera/2026-12-14.dump`),
    an `s3://bucket/key` URL, or a day (`2026-12-14`) in the configured bucket. An S3 copy is
    downloaded to `data/backups/restore-<name>`."""
    local = Path(source).expanduser()
    if local.is_file():
        return local
    if source.startswith("s3://"):
        name, _, key = source.removeprefix("s3://").partition("/")
        where = bucket() or Bucket(name=name, prefix="", region=None)
        where = Bucket(name=name, prefix=where.prefix, region=where.region)
    else:
        found = bucket()
        if found is None:
            raise BackupFailed(f"{source} isn't a file here, and WERA_BACKUP_BUCKET isn't set to look in S3.")
        where = found
        key = where.key(date.fromisoformat(source)) if _DATE.match(source) else source
    if not key:
        raise BackupFailed(f"{source} names no S3 object.")
    folder = backup_dir()
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"restore-{Path(key).name}"
    s3 = client or _s3_client(where)
    try:
        s3.download_file(where.name, key, str(out))
    except Exception as exc:  # noqa: BLE001
        out.unlink(missing_ok=True)
        raise BackupFailed(f"Couldn't download s3://{where.name}/{key}: {type(exc).__name__}: {exc}") from exc
    return out


def restore(dump: Path, target: str, *, allow_live: bool = False, schemas: tuple[str, ...] = ()) -> str:
    """`pg_restore --no-owner` one dump into `target`. Refuses a target that is this install's own
    database unless `allow_live`. The password goes in `PGPASSWORD`, never on the command line.
    Returns pg_restore's own output (its warnings); raises `BackupFailed` when it fails."""
    if not allow_live and any(same_database(target, live) for live in live_urls()):
        raise BackupFailed(
            "Refusing to restore over this install's own database (DATABASE_URL). Restore into a scratch "
            "database or a Supabase branch, check it, then switch over; --i-know overrides this."
        )
    url = make_url(target)
    if url.get_backend_name() != "postgresql":
        raise BackupFailed("The restore target must be a postgresql:// URL.")
    pg_restore = shutil.which("pg_restore")
    if pg_restore is None:
        raise BackupFailed("pg_restore isn't on PATH. It comes with Postgres (brew install postgresql@17).")
    env = {**os.environ}
    if url.password:
        env["PGPASSWORD"] = url.password
    # Rebuilt without the password (`URL.set(password=None)` keeps it): host, port, user, database, query.
    bare = URL.create("postgresql", url.username, None, url.host, url.port, url.database, url.query)
    conninfo = bare.render_as_string(hide_password=False)
    command = [pg_restore, "--no-owner", "--no-privileges", f"--dbname={conninfo}"]
    command += [f"--schema={schema}" for schema in schemas]
    command.append(str(dump))
    with logfire.span("database restore", database=url.database):
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=3600, check=False)  # noqa: S603
    if result.returncode != 0:
        raise BackupFailed(f"pg_restore failed (exit {result.returncode}): {result.stderr.strip()[-1500:]}")
    return result.stderr.strip()

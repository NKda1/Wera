"""15 Dec (M48): operations for the beta.

The nightly dump copied to S3 (a fake client: no network), skipped without a bucket, the restore that
refuses the live database, the deploy script that at least parses, and the welcome email sent once.
"""

import asyncio
import shutil
import subprocess
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from wera_agent.cli import main
from wera_agent.clock import parse_ms
from wera_agent.db import backup
from wera_agent.db.models import JobRunRow, UserRow
from wera_agent.db.session import transaction
from wera_agent.email import welcome
from wera_agent.services import accounts, email, email_welcome, job_runs, leader
from wera_agent.services.accounts import ensure_account
from wera_agent.services.store import get_kv
from wera_agent.settings import get_settings
from wera_agent.tenancy import LOCAL

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def settings_fresh():
    get_settings.cache_clear()
    leader.install(None)
    yield
    get_settings.cache_clear()


class FakeS3:
    """The four calls `db.backup` makes, against a dict."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.extra: dict[tuple[str, str], dict] = {}

    def upload_file(self, filename, bucket, key, ExtraArgs=None):  # noqa: N803, ANN001
        self.objects[(bucket, key)] = Path(filename).read_bytes()
        self.extra[(bucket, key)] = dict(ExtraArgs or {})

    def download_file(self, bucket, key, filename):  # noqa: ANN001
        Path(filename).write_bytes(self.objects[(bucket, key)])

    def get_paginator(self, name):  # noqa: ANN001
        assert name == "list_objects_v2"
        objects = self.objects

        class Pager:
            def paginate(self, Bucket, Prefix):  # noqa: N803, ANN001
                yield {
                    "Contents": [
                        {"Key": key, "Size": len(body), "LastModified": datetime(2026, 12, 15, 3, 0)}
                        for (name, key), body in objects.items()
                        if name == Bucket and key.startswith(Prefix)
                    ]
                }

        return Pager()


@pytest.fixture
def s3(monkeypatch) -> FakeS3:
    fake = FakeS3()
    monkeypatch.setattr(backup, "_s3_client", lambda where: fake)
    return fake


@pytest.fixture
def with_bucket(monkeypatch):
    monkeypatch.setenv("WERA_BACKUP_BUCKET", "wera-backups")
    monkeypatch.setenv("WERA_BACKUP_PREFIX", "prod")
    get_settings.cache_clear()


@pytest.fixture
def no_bucket(monkeypatch):
    monkeypatch.delenv("WERA_BACKUP_BUCKET", raising=False)
    get_settings.cache_clear()


def a_dump(folder: Path, stamp: str = "20261215-0300") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"wera-{stamp}.dump"
    out.write_bytes(b"PGDMP fake")
    return out


def rows(job: str) -> list[JobRunRow]:
    with transaction(LOCAL) as session:
        return list(session.scalars(select(JobRunRow).where(JobRunRow.job == job).order_by(JobRunRow.id)))


# ---- the copy to S3 ----------------------------------------------------------------------------------


class TestUpload:
    def test_a_dump_goes_to_the_days_key_encrypted(self, with_bucket, s3, tmp_path):  # noqa: ARG002
        key = backup.upload(a_dump(tmp_path))
        assert key == "prod/2026-12-15.dump"
        assert s3.objects[("wera-backups", key)] == b"PGDMP fake"
        assert s3.extra[("wera-backups", key)] == {"ServerSideEncryption": "AES256"}

    def test_no_bucket_no_upload(self, no_bucket, s3, tmp_path):  # noqa: ARG002
        assert backup.upload(a_dump(tmp_path)) is None
        assert s3.objects == {}

    def test_a_refused_upload_says_where(self, with_bucket, monkeypatch, tmp_path):  # noqa: ARG002
        class Refusing(FakeS3):
            def upload_file(self, *args, **kwargs):  # noqa: ANN002, ANN003
                raise PermissionError("AccessDenied")

        with pytest.raises(backup.BackupFailed, match="s3://wera-backups/prod/2026-12-15.dump"):
            backup.upload(a_dump(tmp_path), client=Refusing())

    def test_the_nightly_job_records_the_upload(self, client, with_bucket, s3, monkeypatch, tmp_path):  # noqa: ARG002
        monkeypatch.setattr(backup, "backup", lambda: a_dump(tmp_path))
        asyncio.run(job_runs.tracked("nightly-backup", asyncio.to_thread, backup.nightly))
        assert rows("nightly-backup")[0].status == "ok"
        assert rows("nightly-backup")[0].detail["upload"] == "prod/2026-12-15.dump"
        assert [r.status for r in rows(backup.UPLOAD_JOB)] == ["ok"]
        assert ("wera-backups", "prod/2026-12-15.dump") in s3.objects

    def test_without_a_bucket_the_upload_is_recorded_skipped(self, client, no_bucket, s3, monkeypatch, tmp_path):  # noqa: ARG002
        monkeypatch.setattr(backup, "backup", lambda: a_dump(tmp_path))
        asyncio.run(job_runs.tracked("nightly-backup", asyncio.to_thread, backup.nightly))
        assert rows("nightly-backup")[0].status == "ok"  # the dump itself happened
        (upload,) = rows(backup.UPLOAD_JOB)
        assert upload.status == "skipped" and "WERA_BACKUP_BUCKET" in upload.detail["reason"]
        assert s3.objects == {}

    def test_list_shows_both_copies(self, with_bucket, s3, monkeypatch, tmp_path, capsys):
        monkeypatch.setattr(backup, "backup_dir", lambda: tmp_path)
        backup.upload(a_dump(tmp_path))
        assert main(["backup", "list"]) == 0
        out = capsys.readouterr().out
        assert "local" in out and "wera-20261215-0300.dump" in out
        assert "s3" in out and "prod/2026-12-15.dump" in out
        assert len(s3.objects) == 1


# ---- restore -------------------------------------------------------------------------------------------


class TestRestore:
    def test_same_database_ignores_driver_password_and_query(self):
        assert backup.same_database(
            "postgresql+psycopg://wera:one@db.example.com:5432/wera?sslmode=require",
            "postgresql://wera:two@DB.example.com/wera",
        )
        assert not backup.same_database("postgresql://wera@db.example.com/wera", "postgresql://wera@db.example.com/scratch")

    def test_refuses_the_live_database(self, monkeypatch, tmp_path):
        live = "postgresql://wera:secret@db.example.com:5432/wera"
        monkeypatch.setenv("DATABASE_URL", live)
        get_settings.cache_clear()
        with pytest.raises(backup.BackupFailed, match="Refusing"):
            backup.restore(a_dump(tmp_path), "postgresql+psycopg://wera:other@db.example.com/wera")

    def test_the_cli_refuses_the_live_database_before_asking(self, monkeypatch, tmp_path, capsys):
        live = "postgresql://wera:secret@db.example.com:5432/wera"
        monkeypatch.setenv("DATABASE_URL", live)
        get_settings.cache_clear()
        monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("asked to confirm a refused restore"))
        assert main(["backup", "restore", "--from", str(a_dump(tmp_path)), "--to", live]) == 1
        assert "Refusing" in capsys.readouterr().err

    def test_a_restore_runs_pg_restore_no_owner_without_the_password_on_the_command_line(self, monkeypatch, tmp_path):
        ran: list[tuple[list[str], dict]] = []

        def run(command, **kwargs):  # noqa: ANN001, ANN003
            ran.append((command, kwargs["env"]))
            return SimpleNamespace(returncode=0, stderr="")

        monkeypatch.setattr(backup.shutil, "which", lambda name: f"/usr/bin/{name}")
        monkeypatch.setattr(backup.subprocess, "run", run)
        dump = a_dump(tmp_path)
        backup.restore(
            dump, "postgresql://postgres:hunter2@scratch.example.com:6543/postgres?sslmode=require", schemas=("public",)
        )
        command, env = ran[0]
        assert command[0] == "/usr/bin/pg_restore" and "--no-owner" in command and "--schema=public" in command
        assert command[-1] == str(dump)
        assert "hunter2" not in " ".join(command) and env["PGPASSWORD"] == "hunter2"
        assert "--dbname=postgresql://postgres@scratch.example.com:6543/postgres?sslmode=require" in command

    def test_the_cli_needs_the_database_name_typed(self, monkeypatch, tmp_path, capsys):
        monkeypatch.setattr(backup, "restore", lambda *a, **k: pytest.fail("restored without confirmation"))
        monkeypatch.setattr("builtins.input", lambda prompt: "nope")
        target = "postgresql://postgres:x@scratch.example.com/scratch"
        assert main(["backup", "restore", "--from", str(a_dump(tmp_path)), "--to", target]) == 1
        assert "Not restored" in capsys.readouterr().err

    def test_a_day_in_the_bucket_is_downloaded(self, with_bucket, s3, monkeypatch, tmp_path):  # noqa: ARG002
        monkeypatch.setattr(backup, "backup_dir", lambda: tmp_path / "backups")
        s3.objects[("wera-backups", "prod/2026-12-14.dump")] = b"yesterday"
        got = backup.fetch("2026-12-14")
        assert got.read_bytes() == b"yesterday" and got.name == "restore-2026-12-14.dump"
        assert backup.fetch("s3://wera-backups/prod/2026-12-14.dump").read_bytes() == b"yesterday"

    def test_the_key_is_the_dumps_day(self, with_bucket):  # noqa: ARG002
        where = backup.bucket()
        assert where is not None and where.key(date(2026, 1, 2)) == "prod/2026-01-02.dump"


# ---- deploy.sh ----------------------------------------------------------------------------------------


def test_deploy_script_parses():
    script = ROOT / "scripts" / "deploy.sh"
    assert script.exists()
    checker = shutil.which("shellcheck")
    command = [checker, str(script)] if checker else ["bash", "-n", str(script)]
    result = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603
    assert result.returncode == 0, result.stdout + result.stderr


# ---- the welcome email ----------------------------------------------------------------------------------


@pytest.fixture
def mail(monkeypatch):
    sent: list[tuple[str, str, str | None]] = []
    monkeypatch.setattr(
        email, "send", lambda to, subject, html, text, **kw: sent.append((to, subject, kw.get("idempotency_key"))) or True
    )
    return sent


@pytest.fixture
def live_hosted(monkeypatch):
    monkeypatch.setenv("WERA_DEMO_MODE", "false")
    monkeypatch.setenv("WERA_HOSTED", "true")
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setenv("EMAIL_FROM", "WERA <hello@mail.example.com>")
    get_settings.cache_clear()
    # Inline, not on a thread, so the test sees the send.
    monkeypatch.setattr(email_welcome, "start", email_welcome.send_welcome)


class TestWelcome:
    """19 Dec (launch roadmap): the welcome goes when onboarding is done — the first profile save — not at
    the first confirmed sign-in, so it can say the first search is running."""

    def test_the_template(self):
        subject, html, text = welcome.render(None, "https://wera.example.com/")
        assert subject == "Welcome to WERA"
        assert "https://wera.example.com/jobs" in html and "https://wera.example.com/jobs" in text
        # The search may not start (a cap, one already running), so the email doesn't say it is running.
        assert "your first search starts now" in text and "Check your shortlist" in text
        assert html.startswith("<!DOCTYPE html>")

    def test_a_confirmed_sign_in_alone_sends_nothing(self, client, live_hosted, mail):  # noqa: ARG002
        with transaction("ana") as session:
            ensure_account(session, "ana", email="ana@example.com", email_verified=True)
        assert mail == []

    def test_sent_once_when_onboarding_is_done(self, client, live_hosted, mail):  # noqa: ARG002
        with transaction("ana") as session:
            ensure_account(session, "ana", email="ana@example.com", email_verified=True)
        for _ in range(2):
            with transaction("ana") as session:
                email_welcome.after_onboarding(session, "ana")
        assert mail == [("ana@example.com", "Welcome to WERA", "welcome-ana")]
        with transaction("ana") as session:
            assert get_kv(session, email_welcome.SENT_KEY)

    def test_a_slow_onboarder_still_gets_it_but_not_an_account_from_before_the_welcome(self, client, live_hosted, mail, monkeypatch):  # noqa: ARG002
        monkeypatch.setattr(accounts, "now_ms", lambda: parse_ms("2027-01-15T12:00:00Z"))
        for name, created in (("fay", "2026-12-16T09:00:00Z"), ("gus", "2026-12-01T09:00:00Z")):
            with transaction(name) as session:
                ensure_account(session, name, email=f"{name}@example.com", email_verified=True)
                session.get(UserRow, name).created_at = created
            with transaction(name) as session:
                email_welcome.after_onboarding(session, name)
        assert [to for to, _, _ in mail] == ["fay@example.com"]

    def test_not_to_an_unconfirmed_address(self, client, live_hosted, mail):  # noqa: ARG002
        with transaction("ben") as session:
            ensure_account(session, "ben", email="ben@example.com", email_verified=False)
            assert email_welcome.after_onboarding(session, "ben") is False
        assert mail == []

    def test_a_rolled_back_save_welcomes_nobody(self, client, live_hosted, mail):  # noqa: ARG002
        with transaction("cy") as session:
            ensure_account(session, "cy", email="cy@example.com", email_verified=True)
        with pytest.raises(RuntimeError), transaction("cy") as session:
            email_welcome.after_onboarding(session, "cy")
            raise RuntimeError("the request failed")
        assert mail == []

    def test_not_in_demo_mode(self, client, mail, monkeypatch):  # noqa: ARG002
        monkeypatch.setenv("WERA_HOSTED", "true")
        monkeypatch.setenv("RESEND_API_KEY", "re_test")
        monkeypatch.setenv("EMAIL_FROM", "WERA <hello@mail.example.com>")
        get_settings.cache_clear()
        assert get_settings().wera_demo_mode is True
        monkeypatch.setattr(email_welcome, "start", lambda *a: pytest.fail("welcome queued in demo mode"))
        with transaction("dee") as session:
            ensure_account(session, "dee", email="dee@example.com", email_verified=True)
            email_welcome.after_onboarding(session, "dee")
        assert mail == []

    def test_not_without_resend(self, client, live_hosted, mail, monkeypatch):  # noqa: ARG002
        monkeypatch.delenv("RESEND_API_KEY")
        get_settings.cache_clear()
        with transaction("eve") as session:
            ensure_account(session, "eve", email="eve@example.com", email_verified=True)
            email_welcome.after_onboarding(session, "eve")
        assert mail == []

    def test_saving_the_profile_asks_for_the_welcome(self, api, monkeypatch):
        asked: list[str] = []
        monkeypatch.setattr(email_welcome, "after_onboarding", lambda _session, account: asked.append(account) or False)
        api.ok("PUT", "/profile", api.ok("GET", "/profile"))
        assert asked == [LOCAL]

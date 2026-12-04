"""`wera companies import` (A4, 30 Nov): the boards WERA knew before the shared table, restored into it.

The importer reads four places. The tests pin what a dry run may do (nothing written), what a real run
writes (only the answered boards), and what a rerun does (nothing). The live fetch is stubbed here; the
board cache and the breaker have their own tests in test_ats_board_cache.py.
"""

import sqlite3
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import select

from wera_agent.clock import iso, now_ms
from wera_agent.config import Company
from wera_agent.db.models import AccountWatchRow, CompanyRow
from wera_agent.db.session import transaction
from wera_agent.schemas.jobs import Ats, Job, JobSource, Location
from wera_agent.services import companies as watchlist
from wera_agent.services import company_import
from wera_agent.services.store import save_job
from wera_agent.sources import ats_feeds

TODAY = date(2026, 11, 30)

YAML = """
watch_titles: []
companies:
- name: Acme
  vendor: greenhouse
  token: acme
  discovered_on: '2026-11-20'
  matched: Analyst
- name: Dead Co
  vendor: lever
  token: deadco
  discovered_on: '2026-11-20'
- name: Empty Ltd
  vendor: ashby
  token: emptyltd
  discovered_on: '2026-11-13'
- name: Demo Board
  vendor: greenhouse
  token: greenhousedemo
  discovered_on: '2026-11-13'
- name: Off Vendor
  vendor: workday
  token: offvendor
"""


@pytest.fixture
def git(monkeypatch):
    """The git source reads this YAML instead of a commit."""
    monkeypatch.setattr(company_import, "git_text", lambda ref: YAML)


@pytest.fixture
def feeds(monkeypatch):
    """Live fetches, by token: a board that answers with jobs, one that answers empty, one that errors."""
    calls: list[str] = []

    def fetch_one(company, *, redis=None):
        calls.append(f"{company.vendor}:{company.token}")
        if company.token == "acme":
            job = ats_feeds.FeedJob(
                ats=Ats(vendor="greenhouse", board_token="acme", job_id="1"),
                title="Analyst",
                company="Acme Capital",
                location=Location(raw="London"),
                apply_url="https://x",
                description="",
                posted_at=None,
            )
            return ats_feeds.Fetched([job])
        if company.token == "emptyltd":
            return ats_feeds.Fetched([])
        if company.token == "deadco":
            return ats_feeds.Fetched([], f"{company.name}: didn't answer (HTTP 404)")
        if company.token == "jobboard":
            return ats_feeds.Fetched([], f"{company.name}: paused", paused=True)
        return ats_feeds.Fetched([])

    monkeypatch.setattr(ats_feeds, "fetch_one", fetch_one)
    return calls


def counts() -> tuple[int, int]:
    with transaction() as session:
        return len(session.scalars(select(CompanyRow)).all()), len(session.scalars(select(AccountWatchRow)).all())


def live_job(job_id: str, token: str, status: str = "new") -> Job:
    return Job(
        id=job_id,
        dedupe_key=f"ats:greenhouse:{token}:{job_id}",
        title="Analyst",
        company="Live Co",
        location=Location(city="London", raw="London"),
        remote="hybrid",
        description_md="x",
        description_status="full",
        apply_url="https://x.example/1",
        sources=[JobSource(channel="board_search", detail="x", seen_at=iso(now_ms()))],
        language="en",
        first_seen=iso(now_ms()),
        lastSeen=iso(now_ms()),
        status=status,
        ats=Ats(vendor="greenhouse", board_token=token, job_id=job_id),
    )


class TestTheSources:
    def test_the_finance_era_commit_holds_46_entries(self):
        """The real commit, read through git: the 46 finance-era boards, not the 47 a grep of the file counts."""
        count, boards = company_import.from_git("fa28754")  # the commit, named here because the import no longer reads it by default
        assert count.entries == 46
        assert count.boards == len(boards) == 46
        assert all(b.vendor in ats_feeds.URLS for b in boards)

    def test_a_board_from_a_job_is_read_from_its_ats_identity(self):
        read, boards = company_import.boards_from_jobs(
            [
                {"ats": {"vendor": "lever", "board_token": "acme", "job_id": "1"}},
                {"title": "no ats"},
                {"ats": {"vendor": "un_careers", "board_token": "x", "job_id": "2"}},
            ]
        )
        assert read == 3
        assert [(b.vendor, b.token) for b in boards] == [("lever", "acme")]

    def test_a_job_with_no_usable_identity_is_read_from_its_apply_link(self):
        read, boards = company_import.boards_from_jobs(
            [
                {"applyUrl": "https://acme.recruitee.com/o/analyst"},
                {
                    "ats": {"vendor": "un_careers", "board_token": "x", "job_id": "2"},
                    "applyUrl": "https://apply.workable.com/unicef/j/AB/",
                },
                {
                    "ats": {"vendor": "lever", "board_token": "wise", "job_id": "3"},
                    "applyUrl": "https://acme.teamtailor.com/jobs/1",
                },
                {"applyUrl": "https://example.com/careers/1"},
            ]
        )
        assert read == 4
        assert [(b.vendor, b.token, b.from_url) for b in boards] == [
            ("recruitee", "acme", True),
            ("workable", "unicef", True),
            ("lever", "wise", False),  # an identity wins over the link
        ]

    def test_a_scratch_url_naming_the_live_database_is_refused(self):
        with pytest.raises(ValueError, match="live database"):
            company_import.refuse_live("postgresql://u:p@localhost:5432/wera")
        company_import.refuse_live("postgresql://u:p@localhost:5432/wera_check_nov28")

    def test_an_sqlite_backup_is_read_from_a_copy(self, tmp_path: Path):
        path = tmp_path / "backup.db"
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE jobs (id TEXT, status TEXT, data TEXT)")
        con.execute(
            'INSERT INTO jobs VALUES (\'a\', \'new\', \'{"ats": {"vendor": "ashby", "board_token": "zed", "job_id": "9"}}\')'
        )
        con.execute(
            'INSERT INTO jobs VALUES (\'b\', \'closed\', \'{"ats": {"vendor": "ashby", "board_token": "old", "job_id": "8"}}\')'
        )
        con.commit()
        con.close()
        count, boards = company_import.from_sqlite(path)
        assert count.entries == 1
        assert [b.token for b in boards] == ["zed"]
        assert path.exists()


class TestTheDryRun:
    def test_a_dry_run_writes_nothing(self, migrated, git, feeds):
        before = counts()
        report = company_import.run(dry_run=True, git_ref="fa28754", today=TODAY, redis=None)
        assert counts() == before == (0, 0)
        assert report.written == 0
        assert report.dry_run is True
        # The answered board would be enabled by a real run, but is not.
        assert [o.state for o in report.outcomes if o.candidate.token == "acme"] == ["answered"]

    def test_a_dry_run_counts_each_source_and_each_answer(self, migrated, git, feeds):
        with transaction() as session:
            save_job(session, live_job("j1", "livehost"), created_at=iso(now_ms()))
        report = company_import.run(dry_run=True, git_ref="fa28754", today=TODAY, redis=None)
        labels = [s.label for s in report.sources]
        assert labels[0].startswith("git fa28754")
        assert "live jobs" in labels
        states = {o.candidate.token: o.state for o in report.outcomes}
        assert states["acme"] == "answered"
        assert states["emptyltd"] == "no jobs"
        assert states["deadco"] == "didn't answer"
        assert report.demo_left_out == 1
        assert "greenhousedemo" not in states

    def test_a_board_already_in_service_is_not_fetched(self, migrated, git, feeds):
        with transaction() as session:
            watchlist.upsert_found(
                session, [Company(name="Acme", vendor="greenhouse", token="acme")], titles=[], countries=[], today=TODAY
            )
        feeds.clear()
        report = company_import.run(dry_run=True, git_ref="fa28754", today=TODAY, redis=None)
        assert "greenhouse:acme" not in feeds
        assert [o.state for o in report.outcomes if o.candidate.token == "acme"] == ["in service"]


class TestTheRealRun:
    def test_only_the_answered_boards_are_enabled(self, migrated, git, feeds):
        report = company_import.run(dry_run=False, git_ref="fa28754", today=TODAY, redis=None)
        assert report.written == 1
        with transaction() as session:
            acme = session.get(CompanyRow, ("greenhouse", "acme"))
            assert acme is not None and acme.enabled and acme.name == "Acme Capital"
            assert acme.source == watchlist.SOURCE_DISCOVERY
            assert acme.discovered_on == date(2026, 11, 20)
            assert session.get(CompanyRow, ("lever", "deadco")) is None
            assert session.get(CompanyRow, ("ashby", "emptyltd")) is None

    def test_a_rerun_writes_nothing_new(self, migrated, git, feeds):
        company_import.run(dry_run=False, git_ref="fa28754", today=TODAY, redis=None)
        after_first = counts()
        feeds.clear()
        second = company_import.run(dry_run=False, git_ref="fa28754", today=TODAY, redis=None)
        assert counts() == after_first
        assert second.written == 0
        assert [o.state for o in second.outcomes if o.candidate.token == "acme"] == ["in service"]
        assert "greenhouse:acme" not in feeds

    def test_a_real_run_writes_no_account_watches(self, migrated, git, feeds):
        """The import makes boards available; an account's watch is still its own to add (adopt, discovery)."""
        company_import.run(dry_run=False, git_ref="fa28754", today=TODAY, redis=None)
        assert counts()[1] == 0

    def test_a_job_board_restored_from_the_jobs_is_kept_as_a_jobs_source(self, migrated, git, feeds, monkeypatch):
        with transaction() as session:
            save_job(session, live_job("j1", "acme"), created_at=iso(now_ms()))
        monkeypatch.setattr(company_import, "git_text", lambda ref: "companies: []\n")
        company_import.run(dry_run=False, git_ref="fa28754", today=TODAY, redis=None)
        with transaction() as session:
            row = session.get(CompanyRow, ("greenhouse", "acme"))
            assert row is not None and row.source == watchlist.SOURCE_JOBS

    def test_a_job_with_only_an_apply_link_seeds_its_board(self, migrated, git, feeds, monkeypatch):
        """3 Dec: a Teamtailor job found by a Google search carries no `ats`, but its link names the board."""
        searched = live_job("j2", "unused").model_copy(
            update={"ats": None, "apply_url": "https://acme.teamtailor.com/jobs/4471023-analyst", "dedupe_key": "x:j2"}
        )
        with transaction() as session:
            save_job(session, searched, created_at=iso(now_ms()))
        monkeypatch.setattr(company_import, "git_text", lambda ref: "companies: []\n")
        report = company_import.run(dry_run=False, git_ref="fa28754", today=TODAY, redis=None)
        assert "teamtailor:acme" in feeds
        assert report.written == 1
        with transaction() as session:
            row = session.get(CompanyRow, ("teamtailor", "acme"))
            assert row is not None and row.enabled and row.source == watchlist.SOURCE_JOBS

    def test_link_only_boards_are_capped_per_run(self, migrated, git, feeds, monkeypatch):
        monkeypatch.setattr(company_import, "git_text", lambda ref: "companies: []\n")
        with transaction() as session:
            for n in range(3):
                job = live_job(f"j{n}", "unused").model_copy(
                    update={"ats": None, "apply_url": f"https://employer{n}.bamboohr.com/careers/{n}", "dedupe_key": f"x:{n}"}
                )
                save_job(session, job, created_at=iso(now_ms()))
        report = company_import.run(dry_run=True, git_ref="fa28754", today=TODAY, redis=None, url_limit=2)
        assert len([k for k in feeds if k.startswith("bamboohr:")]) == 2
        assert report.held_back == 1

    def test_the_import_does_not_cap_boards_a_file_or_an_identity_named(self, migrated, git, feeds):
        """A restore is a person's own one-off: only the link-only guesses are capped."""
        report = company_import.run(dry_run=True, git_ref="fa28754", today=TODAY, redis=None, url_limit=0)
        assert {"greenhouse:acme", "lever:deadco", "ashby:emptyltd"} <= set(feeds)
        assert report.held_back == 0

    def test_a_paused_board_is_not_counted_as_a_failure(self, migrated, git, feeds, monkeypatch):
        monkeypatch.setattr(
            company_import,
            "git_text",
            lambda ref: "companies:\n- name: Job Board\n  vendor: lever\n  token: jobboard\n  discovered_on: '2026-11-20'\n",
        )
        report = company_import.run(dry_run=False, git_ref="fa28754", today=TODAY, redis=None)
        assert [o.state for o in report.outcomes] == ["paused"]
        with transaction() as session:
            assert session.get(CompanyRow, ("lever", "jobboard")) is None


class TestTheCommand:
    def test_the_command_refuses_in_demo_mode_before_any_read(self, migrated, monkeypatch):
        """Demo mode makes no outbound requests, so the import (a dry run included) doesn't start."""
        from wera_agent.cli import main

        monkeypatch.setattr(company_import, "git_text", lambda ref: pytest.fail("the git source was read"))
        assert main(["companies", "import", "--dry-run"]) == 1

    def test_a_scratch_url_for_the_live_database_is_a_clean_error(self, migrated, git, feeds, monkeypatch, capsys):
        from wera_agent.cli import main
        from wera_agent.settings import get_settings

        monkeypatch.setattr(get_settings(), "wera_demo_mode", False)
        assert main(["companies", "import", "--dry-run", "--scratch-url", "postgresql://u:p@h/wera"]) == 1
        assert "live database" in capsys.readouterr().err

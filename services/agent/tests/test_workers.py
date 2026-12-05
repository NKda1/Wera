"""4 Dec (M5): the agent as several processes — `wera prepare` once, `wera scheduler` alone, and
`wera serve` with N API workers that skip what those two already did."""

import pytest
from fastapi.testclient import TestClient

from wera_agent import cli
from wera_agent.clock import iso, now_ms
from wera_agent.db.models import IntakeRunRow
from wera_agent.db.session import transaction
from wera_agent.settings import get_settings

from .conftest import TOKEN


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setenv("WERA_DEMO_MODE", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def split(monkeypatch):
    """The environment `pnpm dev` and the container give the agent and the scheduler."""
    monkeypatch.setenv("WERA_PREPARED", "1")
    monkeypatch.setenv("WERA_SCHEDULER", "external")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _orphan(run_id: str = "run-orphan") -> None:
    with transaction() as session:
        session.add(IntakeRunRow(id=run_id, channel="board_search", status="running", started_at=iso(now_ms() - 60_000)))


def _status(run_id: str = "run-orphan") -> str:
    with transaction() as session:
        return session.get(IntakeRunRow, run_id).status


class TestPrepare:
    def test_it_migrates_seeds_and_settles_runs_a_dead_process_left_running(self, live):
        from wera_agent.main import prepare
        from wera_agent.services.seed import is_seeded

        assert prepare() == 0  # an empty database: migrated and seeded, nothing to settle
        with transaction() as session:
            assert is_seeded(session)
        _orphan()
        assert prepare() == 1
        assert _status() == "failed"


class TestTheWorkersLifespan:
    def test_a_prepared_worker_neither_migrates_nor_settles(self, live, split, monkeypatch):
        """With several workers, a worker that settled at start-up would fail the others' live runs."""
        from wera_agent import main

        main.prepare()
        _orphan()
        monkeypatch.setattr(main, "ensure_database", lambda: pytest.fail("a prepared worker migrated"))
        monkeypatch.setattr(main, "secure_database", lambda: pytest.fail("a prepared worker secured the tables"))
        with TestClient(main.create_app(), headers={"Authorization": f"Bearer {TOKEN}"}) as c:
            assert c.get("/healthz").json()["ok"] is True
        assert _status() == "running"

    def test_with_the_schedule_elsewhere_a_worker_starts_no_scheduler_resume_or_sweep(self, live, split, monkeypatch):
        from wera_agent import main
        from wera_agent.api import scheduler

        main.prepare()

        async def no_resume() -> int:
            pytest.fail("a worker resumed drafts the scheduler process resumes")

        monkeypatch.setattr("wera_agent.graphs.application.resume_unfinished", no_resume)
        monkeypatch.setattr(main, "_sweep_if_due", lambda: pytest.fail("a worker ran the start-up sweep"))
        with TestClient(main.create_app(), headers={"Authorization": f"Bearer {TOKEN}"}):
            assert scheduler.describe() == []

    def test_unprepared_it_still_migrates_and_settles_itself(self, live):
        """A single `wera serve`, and every other test, behave as before."""
        from wera_agent import main

        main.prepare()
        _orphan()
        with TestClient(main.create_app(), headers={"Authorization": f"Bearer {TOKEN}"}):
            pass
        assert _status() == "failed"


class TestTheCommands:
    @pytest.fixture
    def served(self, monkeypatch):
        calls: list[dict] = []
        monkeypatch.setattr("uvicorn.run", lambda app, **kw: calls.append({"app": app, **kw}))
        return calls

    def test_prepare_and_scheduler_are_commands(self, monkeypatch):
        ran: list[str] = []
        monkeypatch.setattr("wera_agent.main.prepare", lambda: ran.append("prepare") or 0)

        async def run_process() -> None:
            ran.append("scheduler")

        monkeypatch.setattr("wera_agent.api.scheduler.run_process", run_process)
        assert cli.main(["prepare"]) == 0
        assert cli.main(["scheduler"]) == 0
        assert ran == ["prepare", "scheduler"]

    def test_serve_runs_agent_workers_processes(self, split, served, monkeypatch):
        monkeypatch.setenv("AGENT_WORKERS", "3")
        get_settings.cache_clear()
        assert cli.main(["serve"]) == 0
        (call,) = served
        assert call["app"] == "wera_agent.main:create_app" and call["factory"] is True and call["workers"] == 3

    def test_the_flag_wins_and_reload_means_one(self, split, served):
        assert cli.main(["serve", "--workers", "2"]) == 0
        assert cli.main(["serve", "--reload", "--workers", "4"]) == 0
        assert [c["workers"] for c in served] == [2, 1]
        assert served[1]["reload"] is True

    def test_one_worker_by_default(self, served):
        assert cli.main(["serve"]) == 0
        assert served[0]["workers"] == 1

    def test_several_workers_without_prepare_and_the_scheduler_elsewhere_are_refused(self, served):
        """Each would migrate, settle the others' runs and run every scheduled job once."""
        assert cli.main(["serve", "--workers", "2"]) == 1
        assert served == []


def test_a_sites_file_written_by_another_worker_is_read_again(tmp_path, monkeypatch):
    """4 Dec (M5): `write_sites` clears only its own worker's cache; the others notice the file."""
    import os

    from wera_agent import config

    (tmp_path / "sites.yaml").write_text("sites: []\n", encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    config.sites_file.cache_clear()
    assert config.sites_file().sites == []
    (tmp_path / "sites.yaml").write_text("sites:\n  - domain: example.com\n    name: Example\n", encoding="utf-8")
    stat = (tmp_path / "sites.yaml").stat()
    os.utime(tmp_path / "sites.yaml", ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))  # a later write
    assert [s.domain for s in config.sites_file().sites] == ["example.com"]
    config.sites_file.cache_clear()

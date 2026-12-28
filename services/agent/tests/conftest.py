import json
import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from wera_agent import clock, tasks
from wera_agent.config import wera
from wera_agent.db.session import make_engine, reset_caches, transaction
from wera_agent.main import create_app
from wera_agent.migrate import wipe_postgres
from wera_agent.paths import FIXTURES_DIR
from wera_agent.schemas.cv import MasterCV
from wera_agent.services import store as store_module
from wera_agent.services.store import Store
from wera_agent.settings import Settings, get_settings

TOKEN = "test-agent-token"

# Set by the `agent-postgres` CI job to run this whole suite on Postgres instead of SQLite.
# SQLite is the default everywhere else, because it needs nothing installed and a developer
# shouldn't have to run a database to run the tests. One schema covers both (`db/models.py`),
# and this is what proves it: the same 290-odd assertions against the other dialect.
POSTGRES_URL = os.environ.get("WERA_TEST_DATABASE_URL")


def _wipe_postgres(url: str) -> None:
    """A clean database per test, the way a fresh SQLite file is.

    Dropping the schema takes the Alembic version table and LangGraph's checkpoint tables with
    it, which matches SQLite, where the checkpoints live in their own throwaway file. Migration
    0011's own schemas go too (`migrate.SCHEMAS`), or one test's archived records would be the
    next one's.
    """
    engine = make_engine(url)
    try:
        with engine.begin() as conn:
            wipe_postgres(conn)
    finally:
        engine.dispose()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch) -> Iterator[None]:
    """A fresh demo database per test, no .env.local, no keys, no tracing, and a frozen clock."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    if POSTGRES_URL:
        _wipe_postgres(POSTGRES_URL)
        monkeypatch.setenv("DATABASE_URL", POSTGRES_URL)
    else:
        monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'wera-test.db'}")
    monkeypatch.setenv("WERA_DEMO_MODE", "true")
    # DEMO-02: tests never send telemetry, even on a machine with a Logfire token.
    monkeypatch.setenv("LOGFIRE_ENABLED", "false")
    monkeypatch.setenv("LOGFIRE_IGNORE_NO_CONFIG", "1")
    monkeypatch.setenv("AGENT_TOKEN", TOKEN)
    # Loopback is open to the tests (the ASGI client needs it), and a developer's own Redis listens
    # there — so the suite points at a port nothing serves. Tests that want a queue get `fakeredis`.
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    # A shell's DEMO_DATABASE_URL would win over the DATABASE_URL set above, since tests run in demo mode.
    for name in (
        "LLM_API_KEY",
        "FIRECRAWL_API_KEY",
        "SERPER_API_KEY",
        "ALERTS_IMAP_APP_PASSWORD",
        "ALERTS_IMAP_USER",
        "DEMO_DATABASE_URL",
        # 15 Dec (M46): no funnel event leaves a test (`analytics_events`); its own tests set a key.
        "POSTHOG_PROJECT_KEY",
        "LOGFIRE_READ_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    # The real embedder downloads a model on first use; a test that runs a real search uses the
    # deterministic hash embedder instead, as the demo does (`prefilter.embedder`).
    from wera_agent.nodes import prefilter

    monkeypatch.setattr(prefilter, "_cached", {"hash": prefilter.HashEmbedder(), "fast": prefilter.HashEmbedder()})
    # 15 Dec (M41): `http.check` resolves every host before a request (`netguard`), and a test's
    # hosts are respx mocks with no real address. Every name answers a public one (TEST-NET-3 is
    # refused, so this is a documentation-safe public address instead); a guard test sets its own.
    from wera_agent import netguard

    monkeypatch.setattr(netguard, "resolver", lambda _host, _port: ["93.184.215.14"])
    # The corpus starts off, whatever config/wera.yaml says (21 Dec: it ships on for every account): the
    # suite was written against the per-account fetch, and the corpus tests switch it on themselves.
    monkeypatch.setattr(wera().matcher, "mode", "legacy")
    monkeypatch.setattr(wera().search, "corpus_first", False)
    monkeypatch.delenv("WERA_MATCHER", raising=False)
    # `cli.small_pool` (run by the crawler and scheduler commands' tests) sets these in the process's
    # environment; set-then-delete makes monkeypatch remove whatever a test leaves, so the next test's
    # engine isn't built with a background process's pool.
    for name in ("DB_POOL_SIZE", "DB_MAX_OVERFLOW", "DB_POOL_TIMEOUT"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    # Every job API starts switched on and unreviewed, whatever config/wera.yaml says (22 Nov): the
    # user's own review dates there would otherwise switch APIs on in tests that mock only the ones
    # they test — Arbeitnow needs no key, so nothing else would stop a real call — and their on/off
    # switches would change what a test sees. A test that wants an
    # API asked reviews it itself (the `reviewed` fixtures); one that wants it off says so.
    for feed_id, cfg in list(wera().feeds.items()):
        monkeypatch.setitem(wera().feeds, feed_id, cfg.model_copy(update={"terms_reviewed_on": None, "enabled": True}))
    # 14 Dec: the daily harvest starts off too, whatever config/wera.yaml says (the user switched it on);
    # a test that wants its scheduled jobs switches it on itself.
    monkeypatch.setattr(wera(), "harvest", wera().harvest.model_copy(update={"enabled": False}))
    # The Upskills analyst (UPSK-08) starts off: on Postgres it runs on the near-miss thread after a
    # search, and a pipeline test that forbids model calls would see it ask one (22 Nov). Its own
    # tests switch it on (`test_upskills_analyst.py`).
    monkeypatch.setattr(wera().upskills, "analyst_terms", 0)
    get_settings.cache_clear()
    reset_caches()
    clock.freeze()
    yield
    clock.reset()
    reset_caches()
    get_settings.cache_clear()


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(), headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        yield c


@pytest.fixture
def clearing_allowed(monkeypatch) -> None:
    """Pin `allow_clear_jobs` on, rather than inheriting `config/wera.yaml`'s answer.

    Only a test that starts a CV fresh or clears jobs needs it. The shipped config keeps it off
    before accounts exist, so such a test would otherwise fail on a line someone flipped.
    """
    pinned = wera().model_copy(update={"allow_clear_jobs": True})
    monkeypatch.setattr(store_module, "wera", lambda: pinned)


@pytest.fixture
def migrated() -> None:
    """The schema, and nothing else — no seed, no app, no scheduler.

    For code that opens its own transactions. The `store` fixture holds one open for the whole
    test, which on SQLite makes a second writer wait out `busy_timeout` and then fail; the crawl
    cache (SRCH-10) is exactly that shape, since it commits per read and write so a crashed run
    keeps what it already paid for.

    `isolated` has already pointed `DATABASE_URL` at a fresh file and cleared the engine cache,
    so applying the migrations is all that's left.
    """
    from wera_agent.migrate import upgrade

    upgrade()


class Api:
    """Calls the agent like the web app does, and returns (status, json)."""

    def __init__(self, c: TestClient):
        self.c = c

    def __call__(self, method: str, path: str, body=None):
        r = self.c.request(method, path, json=body)
        return r.status_code, (r.json() if r.content else None)

    def ok(self, method: str, path: str, body=None):
        status, data = self(method, path, body)
        assert status < 300, (status, data)
        return data

    def code(self, method: str, path: str, body=None) -> str:
        status, data = self(method, path, body)
        return "OK" if status < 300 else data["error"]["code"]


@pytest.fixture
def api(client) -> Api:
    return Api(client)


@pytest.fixture
def outbound(monkeypatch):
    """Demo mode off, for tests of code that makes real requests.

    The shared HTTP client refuses every outbound call in demo mode (DEMO-02), so a test of a
    live source has to turn it off. pytest-socket still fails the test if anything escapes the
    respx mock.
    """
    monkeypatch.setenv("WERA_DEMO_MODE", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def drafted():
    """Waits for the application graph to finish what a request set off.

    A Gate 1 approval returns as soon as the decision is saved; the pack is drafted after the
    response. Tests that care about the pack wait here, which is also what the review screen
    does by polling.
    """

    def wait() -> None:
        tasks.drain(timeout=60)

    return wait


@pytest.fixture
def demo_cv() -> MasterCV:
    return MasterCV.model_validate(json.loads((FIXTURES_DIR / "demo" / "cv.json").read_text()))


@pytest.fixture
def demo_jobs() -> dict:
    return json.loads((FIXTURES_DIR / "demo" / "jobs.json").read_text())


@pytest.fixture
def store(client) -> Iterator[Store]:
    """Direct access to the store, after the app has migrated and seeded the database."""
    with transaction() as session:
        yield Store(session)

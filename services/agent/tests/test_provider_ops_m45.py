"""15 Dec (M45): provider telemetry, the quota forecast, balance alerts, kill switches and `/readyz`.

* A provider call's span carries the provider, endpoint (no query, no key), status, latency, breaker state,
  quota left and a hashed account; `provider.calls` and `provider.latency` are recorded by outcome; the
  day's rollup gets failures, 429s, latency and breaker trips.
* `provider_calls_daily` is one row per (day, provider, account), the day's total included, on SQLite and
  Postgres (`WERA_TEST_DATABASE_URL`); migration 0033 sums the duplicates it finds.
* The forecast's arithmetic; the balance check's 20% threshold and its six-hour limit on emails.
* Each kill switch stops its work; `POST /admin/kill` is audited and, hosted, needs aal2.
* `/readyz`: 200 when the database, Redis and the scheduler's heartbeat answer, 503 when one doesn't.

No real sleeps and no network: fakeredis, respx, the frozen clock (`clock.freeze`, from conftest).
"""

import hashlib
from datetime import date

import fakeredis
import httpx
import logfire
import pytest
from alembic import command
from logfire.testing import InMemoryMetricReader, SimpleSpanProcessor, TestExporter, get_collected_metrics
from sqlalchemy import select, text

from wera_agent import clock, migrate
from wera_agent.config import BreakerConfig, GuardConfig, wera
from wera_agent.db.models import AdminAuditRow, LlmCallRow, ProviderCallsDailyRow
from wera_agent.db.session import engine, transaction
from wera_agent.errors import ApiError
from wera_agent.services import balances, email, forecast, job_runs, kill, provider_rollups
from wera_agent.services.store import Store, set_kv
from wera_agent.settings import get_settings
from wera_agent.sources import feeds, firecrawl_search, provider_telemetry
from wera_agent.sources.provider_guard import OFF_SECONDS, Guard
from wera_agent.tenancy import LOCAL, acting_for

from .conftest import TOKEN

URL = "https://api.example.test/search"
CONFIG = GuardConfig(
    cache_minutes=180, lock_seconds=2, breaker=BreakerConfig(failures=3, window_seconds=60, open_seconds=60), daily={"reed": 100}
)
DAY = "2026-12-15"


@pytest.fixture
def traced():
    """Spans and metrics for one test (as test_observability's)."""
    exporter, reader = TestExporter(), InMemoryMetricReader()
    logfire.configure(
        send_to_logfire=False,
        console=False,
        inspect_arguments=False,
        additional_span_processors=[SimpleSpanProcessor(exporter)],
        metrics=logfire.MetricsOptions(additional_readers=[reader]),
    )
    yield exporter, reader
    exporter.clear()


@pytest.fixture
def redis():
    return fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)


@pytest.fixture
def live(outbound, migrated, monkeypatch):  # noqa: ARG001
    monkeypatch.setenv("REED_API_KEY", "test")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def guard(redis, provider: str = "reed") -> Guard:
    return Guard(redis, provider, config=CONFIG, sleep=lambda _s: None, today=lambda: DAY)


def provider_spans(exporter, provider: str) -> list[dict]:
    """The provider call spans (a log line about the provider carries `provider` too, but no endpoint)."""
    return [
        s
        for s in exporter.exported_spans_as_dict()
        if s["attributes"].get("provider") == provider and "endpoint" in s["attributes"]
    ]


def rollup_rows(provider: str | None = None) -> list[ProviderCallsDailyRow]:
    with transaction(LOCAL) as session:
        query = select(ProviderCallsDailyRow).order_by(ProviderCallsDailyRow.id)
        if provider:
            query = query.where(ProviderCallsDailyRow.provider == provider)
        return list(session.scalars(query))


def metric_points(reader, name: str) -> list[dict]:
    found = next((m for m in get_collected_metrics(reader) if m["name"] == name), None)
    return [] if found is None else found["data"]["data_points"]


# ---- spans and metrics ----------------------------------------------------------------------------


class TestProviderSpans:
    def test_a_job_api_call_carries_every_attribute(self, live, redis, respx_mock, traced):
        exporter, reader = traced
        respx_mock.get(URL).mock(return_value=httpx.Response(200, json={"results": []}))
        with acting_for("acct-1"):
            feeds.call(guard(redis), "reed", URL + "?app_key=secret", params={"keywords": "Data Analyst"})
        (span,) = provider_spans(exporter, "reed")
        attrs = span["attributes"]
        assert attrs["endpoint"] == URL  # host and path; the query (and its key) is gone
        assert attrs["status"] == "200"
        assert isinstance(attrs["latency_ms"], int) and attrs["latency_ms"] >= 0
        assert attrs["breaker_state"] == "closed"
        assert attrs["quota_left"] == int(100 * CONFIG.stop_at * (1 - CONFIG.scheduled_reserve)) - 1
        assert attrs["account_hash"] == hashlib.sha256(b"acct-1").hexdigest()[:12]
        assert "secret" not in str(attrs)
        calls = metric_points(reader, "provider.calls")
        assert any(p["attributes"] == {"provider": "reed", "outcome": "ok"} for p in calls), calls
        assert metric_points(reader, "provider.latency")
        (row,) = rollup_rows("reed")
        assert (row.account, row.calls, row.failures, row.rate_limited) == ("acct-1", 1, 0, 0)

    def test_a_429_is_rate_limited_and_opens_the_breaker(self, live, redis, respx_mock, traced):
        exporter, reader = traced
        respx_mock.get(URL).mock(return_value=httpx.Response(429))
        assert feeds.call(guard(redis), "reed", URL, params={"keywords": "x"})[0] is None
        attrs = provider_spans(exporter, "reed")[0]["attributes"]
        assert (attrs["status"], attrs["breaker_state"]) == ("429", "open")
        assert any(p["attributes"]["outcome"] == "rate_limited" for p in metric_points(reader, "provider.calls"))
        (row,) = rollup_rows("reed")
        assert (row.rate_limited, row.failures, row.breaker_trips) == (1, 0, 1)
        # The next call sees the breaker open, sends nothing and says so.
        feeds.call(guard(redis), "reed", URL, params={"keywords": "y"})
        attrs = provider_spans(exporter, "reed")[1]["attributes"]
        assert (attrs["status"], attrs["breaker_state"]) == ("breaker_open", "open")
        assert len(respx_mock.calls) == 1

    def test_a_server_error_is_a_failure_with_its_latency(self, live, redis, respx_mock, traced):
        exporter, _ = traced
        respx_mock.get(URL).mock(return_value=httpx.Response(503))
        feeds.call(guard(redis), "reed", URL, params={"keywords": "x"})
        assert provider_spans(exporter, "reed")[0]["attributes"]["status"] == "503"
        (row,) = rollup_rows("reed")
        assert (row.failures, row.rate_limited) == (1, 0)

    def test_a_shared_answer_is_cached_and_adds_no_latency(self, live, redis, respx_mock, traced):
        exporter, reader = traced
        respx_mock.get(URL).mock(return_value=httpx.Response(200, json={"results": []}))
        feeds.call(guard(redis), "reed", URL, params={"keywords": "x"})
        latency = rollup_rows("reed")[0].latency_ms_sum
        feeds.call(guard(redis), "reed", URL, params={"keywords": "x"})
        assert provider_spans(exporter, "reed")[1]["attributes"]["status"] == "cached"
        assert any(p["attributes"]["outcome"] == "cached" for p in metric_points(reader, "provider.calls"))
        (row,) = rollup_rows("reed")
        assert (row.calls, row.latency_ms_sum) == (1, latency)

    def test_serper_gets_the_same_attributes(self, outbound, migrated, monkeypatch, respx_mock, traced):  # noqa: ARG002
        from wera_agent.sources import serper

        exporter, _ = traced
        monkeypatch.setenv("SERPER_API_KEY", "test-serper-key")
        get_settings.cache_clear()
        respx_mock.post(serper.ENDPOINT).mock(return_value=httpx.Response(200, json={"organic": []}))
        client = serper.Serper(max_queries=5, sleep=lambda _s: None)
        assert client.search("python jobs", gl="gb", hl="en") == []
        attrs = provider_spans(exporter, "serper")[0]["attributes"]
        assert (attrs["endpoint"], attrs["status"], attrs["breaker_state"]) == (serper.ENDPOINT, "200", "closed")
        assert attrs["account_hash"] == hashlib.sha256(LOCAL.encode()).hexdigest()[:12]

    def test_firecrawl_calls_get_a_span_of_their_own(self, migrated, monkeypatch, traced):  # noqa: ARG002
        exporter, _ = traced
        monkeypatch.setattr(firecrawl_search.time, "sleep", lambda _s: None)

        class InternalServerError(Exception):
            status_code = 500

        tries = iter([InternalServerError("busy"), "a document"])

        def call():
            got = next(tries)
            if isinstance(got, Exception):
                raise got
            return got

        assert firecrawl_search._retrying(call, "scrape https://example.com/job?id=1", []) == "a document"
        attrs = provider_spans(exporter, "firecrawl")[0]["attributes"]
        assert (attrs["endpoint"], attrs["status"]) == (firecrawl_search.SCRAPE_ENDPOINT, "200")
        errors: list[str] = []

        class RateLimitError(Exception):
            pass

        def limited():
            raise RateLimitError("slow down")

        assert firecrawl_search._retrying(limited, "search python", errors) is None
        attrs = provider_spans(exporter, "firecrawl")[1]["attributes"]
        assert (attrs["endpoint"], attrs["status"]) == (firecrawl_search.SEARCH_ENDPOINT, "429")
        row = next(r for r in rollup_rows("firecrawl"))
        assert (row.rate_limited, row.failures) == (1, 0)

    def test_outcomes(self):
        assert [provider_telemetry.outcome_of(s) for s in (200, 204, 429, 500, 404, "cached", "coalesced", "breaker_open")] == [
            "ok",
            "ok",
            "rate_limited",
            "failed",
            "failed",
            "cached",
            "cached",
            "refused",
        ]
        assert (
            provider_telemetry.endpoint_of("https://user:pw@api.example.test/v1/x?api_key=k&q=1")
            == "https://api.example.test/v1/x"
        )


# ---- the rollup ------------------------------------------------------------------------------------


class TestRollupUpsert:
    def test_an_accounts_calls_land_in_one_row(self, migrated):  # noqa: ARG002
        for _ in range(3):
            provider_rollups.record("serper", "acct-1", DAY, calls=1)
        provider_rollups.record("serper", "acct-1", DAY, refusals=1, failures=1, rate_limited=1, latency_ms=250, breaker_trips=1)
        provider_rollups.record("serper", "acct-2", DAY, calls=2)
        rows = rollup_rows("serper")
        assert [
            (r.account, r.calls, r.refusals, r.failures, r.rate_limited, r.latency_ms_sum, r.breaker_trips) for r in rows
        ] == [
            ("acct-1", 3, 1, 1, 1, 250, 1),
            ("acct-2", 2, 0, 0, 0, 0, 0),
        ]

    def test_a_refund_never_takes_a_row_below_zero(self, migrated):  # noqa: ARG002
        provider_rollups.record("serper", "acct-1", DAY, calls=-1)
        provider_rollups.record("serper", "acct-1", DAY, calls=2)
        provider_rollups.record("serper", "acct-1", DAY, calls=-5)
        assert [r.calls for r in rollup_rows("serper")] == [0]

    def test_the_days_total_is_one_row_however_often_it_is_written(self, migrated):  # noqa: ARG002
        provider_rollups._set_total("serper", DAY, calls=10, refusals=1)
        provider_rollups._set_total("serper", DAY, calls=12, refusals=2)
        rows = rollup_rows("serper")
        assert [(r.account, r.calls, r.refusals) for r in rows] == [(None, 12, 2)]

    def test_the_unique_index_holds_on_this_dialect(self, migrated):  # noqa: ARG002
        provider_rollups.record("serper", "acct-1", DAY, calls=1)
        with pytest.raises(Exception), engine().begin() as conn:  # noqa: B017, PT011 — the dialect's IntegrityError
            conn.execute(
                text(
                    "INSERT INTO provider_calls_daily (day, provider, account, calls, refusals) VALUES (:d, 'serper', 'acct-1', 1, 0)"
                ),
                {"d": DAY},
            )

    def test_a_guard_writes_its_trips_and_refusals(self, migrated, redis):  # noqa: ARG002
        g = guard(redis, "adzuna")
        g.trip("HTTP 429")
        (row,) = rollup_rows("adzuna")
        assert row.breaker_trips == 1


class TestMigrationDedup:
    def test_duplicates_are_summed_into_one_row(self):
        cfg = migrate._config()
        command.upgrade(cfg, "0032")
        with engine().begin() as conn:
            insert = text(
                "INSERT INTO provider_calls_daily (day, provider, account, calls, refusals) VALUES (:d, :p, :a, :c, :r)"
            )
            for day, provider, account, calls, refusals in [
                (DAY, "serper", "acct-1", 2, 0),
                (DAY, "serper", "acct-1", 3, 1),
                (DAY, "serper", None, 10, 0),
                (DAY, "serper", None, 5, 2),
                (DAY, "reed", "acct-1", 1, 0),
            ]:
                conn.execute(insert, {"d": day, "p": provider, "a": account, "c": calls, "r": refusals})
        command.upgrade(cfg, "head")
        rows = rollup_rows()
        got = sorted((r.provider, r.account or "", r.calls, r.refusals, r.failures) for r in rows)
        assert got == [("reed", "acct-1", 1, 0, 0), ("serper", "", 15, 2, 0), ("serper", "acct-1", 5, 1, 0)]

    def test_the_postgres_views_read_the_rows(self, migrated):  # noqa: ARG002
        if engine().dialect.name != "postgresql":
            pytest.skip("the analytics views are Postgres only")
        today = date.today().isoformat()
        provider_rollups.record("serper", "acct-1", today, calls=7, latency_ms=700)
        with engine().connect() as conn:
            daily = conn.execute(
                text("select calls, avg_latency_ms from analytics.provider_daily where provider = 'serper'")
            ).one()
            forecast_row = conn.execute(
                text("select avg_daily_7d, month_to_date from analytics.quota_forecast where provider = 'serper'")
            ).one()
        assert (daily.calls, float(daily.avg_latency_ms)) == (7, 100.0)
        assert (float(forecast_row.avg_daily_7d), int(forecast_row.month_to_date)) == (1.0, 7)


# ---- the forecast ----------------------------------------------------------------------------------


@pytest.fixture
def plans(monkeypatch):
    monkeypatch.setattr(wera(), "guard", wera().guard.model_copy(update={"monthly": {"serper": 1000, "firecrawl": 500}}))
    monkeypatch.setattr(wera(), "weekly_budget_usd", 2.0)


class TestForecast:
    def test_the_arithmetic(self, migrated, plans):  # noqa: ARG002
        with transaction(LOCAL) as session:
            session.add(ProviderCallsDailyRow(day="2026-12-01", provider="serper", account=None, calls=200, refusals=0))
            for n in range(9, 15):  # 9–14 Dec: the midnight totals
                session.add(ProviderCallsDailyRow(day=f"2026-12-{n:02d}", provider="serper", account=None, calls=100, refusals=0))
            # Today: an early total, overtaken by the accounts' rows as they are written.
            session.add(ProviderCallsDailyRow(day=DAY, provider="serper", account=None, calls=10, refusals=0))
            session.add(ProviderCallsDailyRow(day=DAY, provider="serper", account="a", calls=30, refusals=0))
            session.add(ProviderCallsDailyRow(day=DAY, provider="serper", account="b", calls=20, refusals=0))
            for n, usd, who in [(10, 1.0, "a"), (12, 2.5, "b"), (15, 0.5, "a"), (1, 4.0, "a")]:
                session.add(
                    LlmCallRow(
                        user_id=who,
                        task="fit.score",
                        tier="score",
                        model="m",
                        cost_usd=usd,
                        called_at=f"2026-12-{n:02d}T10:00:00.000Z",
                    )
                )
        with transaction(LOCAL) as session:
            rows = {r.provider: r for r in forecast.compute(session, today=date(2026, 12, 15), key={"left": 2.0, "total": 10.0})}
        serper = rows["serper"]
        assert (serper.used_7d, serper.month_to_date, serper.plan, serper.left) == (650, 850, 1000, 150)
        assert serper.avg_daily_7d == round(650 / 7, 4)
        assert serper.days_left == round(150 / (650 / 7), 1) == 1.6
        assert serper.days_to_reset == 17 and serper.low
        firecrawl = rows["firecrawl"]
        assert (firecrawl.used_7d, firecrawl.left, firecrawl.days_left, firecrawl.low) == (0, 500, None, False)
        llm = rows["llm"]
        assert (llm.used_7d, llm.month_to_date, llm.left, llm.plan) == (4.0, 8.0, 2.0, 10.0)
        assert llm.days_left == round(2.0 / (4.0 / 7), 1) == 3.5 and llm.low  # under seven days
        assert llm.weekly_budget_usd == 4.0  # two accounts spent this week, $2 each

    def test_the_admin_route(self, client, plans):  # noqa: ARG002
        body = client.get("/admin/forecast").json()
        assert [r["provider"] for r in body["rows"]] == ["serper", "firecrawl", "llm"]
        assert body["balances"] is None


# ---- the balance check -----------------------------------------------------------------------------


@pytest.fixture
def keys(outbound, migrated, monkeypatch):  # noqa: ARG001
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test")
    monkeypatch.setenv("ADMIN_EMAILS", "owner@example.com")
    get_settings.cache_clear()
    job_runs._alerted.clear()
    monkeypatch.setattr(job_runs, "_redis", lambda: None)
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(email, "send", lambda to, subject, _html, _text, **_kw: sent.append((to, subject)) or True)
    yield sent
    job_runs._alerted.clear()
    get_settings.cache_clear()


def mock_balances(respx_mock, *, key_left: float, fc_left: int) -> None:
    respx_mock.get("https://openrouter.ai/api/v1/key").mock(
        return_value=httpx.Response(200, json={"data": {"limit": 10.0, "usage": 10.0 - key_left}})
    )
    respx_mock.get("https://api.firecrawl.dev/v2/team/credit-usage").mock(
        return_value=httpx.Response(200, json={"data": {"remainingCredits": fc_left, "planCredits": 1000}})
    )


class TestBalanceCheck:
    def test_below_twenty_percent_emails_the_admins_once(self, keys, respx_mock, plans):  # noqa: ARG002
        mock_balances(respx_mock, key_left=1.5, fc_left=900)
        result = balances.check()
        rows = {r.name: r for r in result.rows}
        assert rows["openrouter"].low and rows["openrouter"].fraction_left == 0.15
        assert not rows["firecrawl"].low and rows["firecrawl"].fraction_left == 0.9
        assert rows["database"].ok is (engine().dialect.name == "postgresql")
        assert result.alerted == ["openrouter"]
        assert keys == [("owner@example.com", "WERA: openrouter is running low")]
        # Kept for the admin page.
        assert balances.last().alerted == ["openrouter"]
        # Six hours' quiet per balance: the next check finds it low and sends nothing.
        assert balances.check().alerted == [] and len(keys) == 1
        clock.advance(job_runs.ALERT_EVERY_SECONDS * 1000 + 1)
        assert balances.check().alerted == ["openrouter"] and len(keys) == 2

    def test_exactly_twenty_percent_is_not_low(self, keys, respx_mock, plans):  # noqa: ARG002
        mock_balances(respx_mock, key_left=2.0, fc_left=200)
        result = balances.check()
        assert [r.name for r in result.rows if r.low] == [] and keys == []

    def test_a_forecast_under_seven_days_is_low(self, keys, respx_mock, plans):  # noqa: ARG002
        mock_balances(respx_mock, key_left=9.0, fc_left=900)
        with transaction(LOCAL) as session:
            session.add(ProviderCallsDailyRow(day=clock_day(), provider="serper", account="a", calls=700, refusals=0))
        rows = {r.name: r for r in balances.check().rows}
        # 300 of 1,000 left (30%), but at 100 a day that's three days.
        assert rows["serper"].fraction_left == 0.3 and rows["serper"].days_left == 3.0 and rows["serper"].low

    def test_a_provider_that_doesnt_answer_is_a_row_not_a_failure(self, keys, respx_mock, plans):  # noqa: ARG002
        respx_mock.get("https://openrouter.ai/api/v1/key").mock(return_value=httpx.Response(500))
        respx_mock.get("https://api.firecrawl.dev/v2/team/credit-usage").mock(side_effect=httpx.ConnectError("down"))
        rows = {r.name: r for r in balances.check().rows}
        assert not rows["openrouter"].ok and not rows["firecrawl"].ok and keys == []

    def test_the_job_is_scheduled_every_six_hours_when_hosted(self, monkeypatch):
        from wera_agent.api import scheduler

        assert "balance-check" not in {j.id for j in scheduler.build().get_jobs()}
        monkeypatch.setenv("WERA_HOSTED", "true")
        get_settings.cache_clear()
        jobs = {j.id: j for j in scheduler.build().get_jobs()}
        trigger = jobs["balance-check"].trigger
        assert "hour='*/6'" in str(trigger) and "minute='40'" in str(trigger) and str(trigger.timezone) == "UTC"
        get_settings.cache_clear()


def clock_day() -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(clock.now_ms() / 1000, tz=UTC).date().isoformat()


# ---- kill switches ---------------------------------------------------------------------------------


def throw(**switches) -> None:
    """An admin's override, written straight to `kv`."""
    with transaction(LOCAL) as session:
        set_kv(
            session,
            kill.KEY,
            {"kill": {k: v for k, v in switches.items() if k != "off"}, "providersOff": switches.get("off", [])},
        )
    kill.forget()


class TestKillSwitches:
    def test_the_override_wins_over_the_file(self, migrated, monkeypatch):  # noqa: ARG002
        monkeypatch.setattr(wera(), "kill", wera().kill.model_copy(update={"crawler": True}))
        monkeypatch.setattr(wera(), "providers_off", ["serper"])
        kill.forget()
        assert kill.killed("crawler") and kill.provider_off("serper")
        throw(crawler=False, off=["reed"])
        assert not kill.killed("crawler") and kill.provider_off("reed") and not kill.provider_off("serper")

    def test_a_provider_switched_off_is_refused_like_an_open_breaker(self, live, redis, respx_mock):
        throw(off=["reed"])
        g = guard(redis)
        assert g.take() == "provider_off"
        assert g.open_for() == OFF_SECONDS and g.why_open() == "switched off by an admin"
        assert feeds.call(guard(redis), "reed", URL, params={"keywords": "x"}) == (None, "switched off by an admin")
        assert not respx_mock.calls
        assert rollup_rows("reed")[0].refusals == 1
        # Without Redis too.
        assert Guard(None, "reed").take() == "provider_off"

    def test_firecrawl_switched_off_sends_nothing(self, migrated):  # noqa: ARG002
        throw(off=["firecrawl"])
        errors: list[str] = []

        def never():
            raise AssertionError("Firecrawl was asked")

        assert firecrawl_search._retrying(never, "scrape https://example.com", errors) is None
        assert errors == ["scrape https://example.com: Firecrawl is switched off by an admin"]

    def test_the_crawler_claims_no_board(self, migrated):  # noqa: ARG002
        from wera_agent.crawler.run import Crawler

        claimed: list[int] = []
        crawler = Crawler(redis=None)
        crawler.claim = lambda: claimed.append(1)  # type: ignore[method-assign]
        throw(crawler=True)
        crawler.run_once(limit=3)
        assert claimed == []
        throw(crawler=False)
        crawler.run_once(limit=1)
        assert claimed == [1]

    def test_the_harvest_asks_nothing(self, outbound, migrated, redis, respx_mock):  # noqa: ARG002
        from wera_agent.crawler import harvest

        throw(harvest=True)
        out = harvest.run(redis=redis)
        assert out and all(r.skipped == kill.words("harvest") for r in out)
        assert not respx_mock.calls

    def test_scoring_reads_no_allowance(self, migrated):  # noqa: ARG002
        throw(scoring=True)
        with transaction(LOCAL) as session:
            store = Store(session)
            assert store.score_allowance() == 0
            assert store.score_cap_message() == kill.words("scoring")
            with pytest.raises(ApiError) as refused:
                store._assert_score_room()
        assert (refused.value.status, refused.value.code) == (503, "SCORING_PAUSED")

    def test_a_search_is_refused_with_a_503(self, client):
        throw(search=True)
        response = client.post("/intake/run", json={"channels": ["board_search"]})
        assert response.status_code == 503 and response.json()["error"]["code"] == "SEARCH_PAUSED"
        throw(search=False)
        assert (
            client.post("/intake/run", json={"channels": ["board_search"]}).json().get("error", {}).get("code") != "SEARCH_PAUSED"
        )


# ---- the admin endpoint ----------------------------------------------------------------------------

OWNER = "owner@example.com"


def headers(account: str, *, aal: str | None) -> dict[str, str]:
    out = {
        "Authorization": f"Bearer {TOKEN}",
        "x-wera-user": account,
        "x-wera-email": OWNER,
        "x-wera-email-verified": "true",
    }
    if aal:
        out["x-wera-aal"] = aal
    return out


class TestAdminKill:
    def test_setting_a_switch_is_audited_and_in_force(self, client):
        response = client.post("/admin/kill", json={"search": True, "providersOff": ["Serper"]})
        assert response.status_code == 200
        body = response.json()
        assert body["search"] is True and body["providersOff"] == ["serper"] and body["setBy"] == LOCAL
        assert "serper" in body["providers"]
        with transaction(LOCAL) as session:
            audit = session.scalars(select(AdminAuditRow).where(AdminAuditRow.action == "kill.set")).all()
        assert [(a.actor, a.detail["kill"]) for a in audit] == [(LOCAL, {"search": True})]
        assert kill.killed("search") and kill.provider_off("serper")
        # A switch left out keeps what it was.
        assert client.post("/admin/kill", json={"crawler": True}).json()["search"] is True
        assert client.get("/admin/kill").json()["crawler"] is True

    def test_an_unknown_provider_is_refused(self, client):
        response = client.post("/admin/kill", json={"providersOff": ["nobody"]})
        assert response.status_code == 422

    def test_hosted_it_needs_a_second_factor(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_EMAILS", OWNER)
        monkeypatch.setenv("WERA_HOSTED", "true")
        get_settings.cache_clear()
        for path in ("/admin/kill", "/admin/forecast"):
            assert client.get(path, headers=headers("ana", aal="aal1")).json()["error"]["code"] == "MFA_REQUIRED"
        refused = client.post("/admin/kill", json={"search": True}, headers=headers("ana", aal="aal1"))
        assert refused.status_code == 403 and not kill.killed("search")
        allowed = client.post("/admin/kill", json={"search": True}, headers=headers("ana", aal="aal2"))
        assert allowed.status_code == 200 and allowed.json()["setBy"] == "ana"
        get_settings.cache_clear()

    def test_an_ordinary_account_is_refused(self, client, monkeypatch):
        monkeypatch.setenv("WERA_HOSTED", "true")
        get_settings.cache_clear()
        response = client.post("/admin/kill", json={"search": True}, headers=headers("bob", aal="aal2"))
        assert response.json()["error"]["code"] == "NOT_ADMIN"
        get_settings.cache_clear()


# ---- /readyz ---------------------------------------------------------------------------------------


class TestReadyz:
    def test_it_needs_no_token(self, client):
        response = client.get("/readyz", headers={"Authorization": ""})
        assert response.status_code == 200 and response.json()["ok"] is True  # demo mode: the database alone

    def test_no_redis_is_a_503(self, client, outbound):  # noqa: ARG002
        response = client.get("/readyz")
        assert response.status_code == 503
        assert response.json()["checks"]["redis"] == {"ok": False}

    def test_everything_answering_is_a_200(self, client, outbound, redis, monkeypatch):  # noqa: ARG002
        monkeypatch.setattr(job_runs, "_redis", lambda: redis)
        job_runs.beat()
        body = client.get("/readyz").json()
        assert body["ok"] is True and body["checks"]["scheduler"]["ok"] is True

    def test_a_stale_heartbeat_is_a_503(self, client, outbound, redis, monkeypatch):  # noqa: ARG002
        monkeypatch.setattr(job_runs, "_redis", lambda: redis)
        job_runs.beat()
        clock.advance((job_runs.HEARTBEAT_STALE_SECONDS + 1) * 1000)
        response = client.get("/readyz")
        assert response.status_code == 503 and response.json()["checks"]["scheduler"]["ok"] is False

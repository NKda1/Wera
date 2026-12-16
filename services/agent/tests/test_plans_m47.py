"""15 Dec (M47): plans — what one account may use (`users.plan`, `plans:` in config/wera.yaml).

The gates read the plan: the day's scores, the week's model budget, the week's Firecrawl credits, the
day's searches (a 429 PLAN_LIMIT that says when the next frees) and a per-account Serper month in the
provider guard (past it a search skips Serper and still runs). Precedence: the plan, then an admin's
per-account budget. Self-hosted, and for the local account, nothing changes. An admin can change a plan
(audited, aal2 on hosted), through `plans.set_plan`, which Stripe's webhook will call next.
"""

import fakeredis
import httpx
import pytest
import respx
from alembic import command
from pydantic import ValidationError
from sqlalchemy import select, text

from wera_agent.clock import iso, now_ms
from wera_agent.config import PlanConfig, WeraConfig, _load, wera
from wera_agent.db.models import AdminAuditRow, IntakeRunRow, SettingsRow, UserRow
from wera_agent.db.session import transaction
from wera_agent.errors import ApiError
from wera_agent.llm.gateway import weekly_limit
from wera_agent.migrate import _config
from wera_agent.services import erase, plans
from wera_agent.services.accounts import ensure_account
from wera_agent.services.store import Store
from wera_agent.settings import get_settings
from wera_agent.sources import provider_guard, serper
from wera_agent.sources.provider_guard import Guard
from wera_agent.tenancy import LOCAL, PLATFORM, acting_for

from .conftest import TOKEN
from .test_accounts import as_account, give_a_cv_and_profile
from .test_admin_m42 import OWNER, admins, headers  # noqa: F401 — `admins` is a fixture
from .test_search_pipeline import world  # noqa: F401 — a fixture

ANA = "ana"
ORGANIC = {
    "organic": [{"title": "Graduate Software Engineer", "link": "https://builtinlondon.uk/job/1", "snippet": "", "position": 1}]
}


@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setenv("WERA_HOSTED", "true")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def small(monkeypatch):
    """A beta plan small enough to reach in a test."""
    tiny = PlanConfig(scores_per_day=2, weekly_budget_usd=0.5, searches_per_day=2, serper_per_month=3, firecrawl_per_week=40)
    monkeypatch.setitem(wera().plans, "beta", tiny)
    return tiny


def account(name: str = ANA) -> None:
    with transaction(name) as session:
        ensure_account(session, name)


def limits_of(name: str = ANA) -> plans.Limits:
    with transaction(name) as session:
        return plans.plan_limits(session)


def searched(name: str, *, hours_ago: list[float]) -> None:
    """Board searches the account started that long ago, finished."""
    with transaction(name) as session:
        for i, hours in enumerate(hours_ago):
            session.add(
                IntakeRunRow(
                    id=f"run-plan-{name}-{i}",
                    channel="board_search",
                    status="done",
                    started_at=iso(now_ms() - int(hours * 3_600_000)),
                    progress=1,
                    phase="done",
                    done=0,
                    total=0,
                    queries=0,
                    results=0,
                    new_jobs=0,
                    credits_used=0,
                    credits_saved=0,
                    errors=[],
                    duration_ms=0,
                    settled=True,
                )
            )


class TestTheConfig:
    def test_three_plans_beta_by_default_and_beta_is_todays_values(self):
        cfg = wera()
        assert set(cfg.plans) == {"beta", "standard", "pro"} and cfg.default_plan == "beta"
        beta = cfg.plans["beta"]
        assert (beta.scores_per_day, beta.weekly_budget_usd, beta.firecrawl_per_week) == (
            cfg.max_scored_per_day,
            cfg.weekly_budget_usd,
            cfg.max_credits_per_week,
        )
        assert (beta.searches_per_day, beta.serper_per_month) == (6, 1500)
        assert cfg.plans["pro"].scores_per_day > beta.scores_per_day

    def test_without_a_plans_section_beta_is_there(self):
        raw = {k: v for k, v in _load("wera.yaml").items() if k not in ("plans", "default_plan")}
        cfg = WeraConfig.model_validate(raw)
        assert list(cfg.plans) == ["beta"] and cfg.plans["beta"].scores_per_day == 100

    @pytest.mark.parametrize(
        ("change", "said"),
        [
            ({"default_plan": "gold"}, "default_plan 'gold'"),
            ({"plans": {"gold": {**wera().plans["beta"].model_dump()}}}, "gold isn't a plan"),
            ({"plans": {"beta": {**wera().plans["beta"].model_dump(), "searches_per_day": -1}}}, "greater than or equal"),
            ({"plans": {"beta": {**wera().plans["beta"].model_dump(), "typo": 1}}}, "Extra inputs"),
            ({"plans": {"beta": {"scores_per_day": 1}}}, "Field required"),
        ],
    )
    def test_a_bad_plans_section_is_refused(self, change, said):
        with pytest.raises(ValidationError) as bad:
            WeraConfig.model_validate({**_load("wera.yaml"), **change})
        assert said in str(bad.value)

    def test_a_plan_the_file_no_longer_lists_reads_as_the_default(self):
        assert wera().plan("gone") == wera().plans["beta"] and wera().plan("pro") == wera().plans["pro"]


class TestLimits:
    def test_self_hosted_nothing_changes(self, client):  # noqa: ARG002 — the seeded database
        limits = limits_of(LOCAL)
        assert not limits.applies and limits.searches_per_day is None and limits.serper_per_month is None
        assert (limits.scores_per_day, limits.firecrawl_per_week) == (wera().max_scored_per_day, wera().max_credits_per_week)

    def test_hosted_the_local_account_has_no_plan_caps_either(self, client, hosted, small):  # noqa: ARG002
        limits = limits_of(LOCAL)
        assert not limits.applies and limits.scores_per_day == wera().max_scored_per_day and limits.searches_per_day is None

    def test_hosted_an_account_has_its_plans(self, client, hosted, small):  # noqa: ARG002
        account()
        limits = limits_of()
        assert limits.applies and limits.plan == "beta"
        assert (limits.scores_per_day, limits.searches_per_day, limits.serper_per_month, limits.firecrawl_per_week) == (
            2,
            2,
            3,
            40,
        )
        with transaction(LOCAL) as session:
            plans.set_plan(session, ANA, "pro", "cli")
        assert limits_of().scores_per_day == wera().plans["pro"].scores_per_day

    def test_an_admins_budget_wins_over_the_plans(self, client, hosted, small):  # noqa: ARG002
        account()
        with transaction(ANA) as session:
            row = session.scalars(select(SettingsRow)).one()
            row.data = {**row.data, "weeklyBudgetUsd": 50, "adminWeeklyBudgetUsd": 7}
        limits = limits_of()
        assert (limits.weekly_budget_usd, limits.admin_budget_usd) == (7, 7)


class TestTheGates:
    def test_the_days_scores_are_the_plans(self, client, hosted, small):  # noqa: ARG002
        account()
        with transaction(ANA) as session:
            store = Store(session)
            assert store.score_allowance() == 2
            assert "limit of 2 jobs" in store.score_cap_message()

    def test_the_weeks_budget_is_the_plans_whatever_the_person_saved(self, client, hosted, small):  # noqa: ARG002
        account()
        with transaction(ANA) as session:
            assert weekly_limit(session, {"weeklyBudgetUsd": 100}) == 0.5
            assert weekly_limit(session, {"weeklyBudgetUsd": 0.2}) == 0.2  # lower is the person's to choose
            assert weekly_limit(session, {"weeklyBudgetUsd": 100, "adminWeeklyBudgetUsd": 9}) == 9

    def test_the_weeks_firecrawl_is_the_plans(self, client, hosted, small):  # noqa: ARG002
        account()
        with transaction(ANA) as session:
            store = Store(session)
            assert store.firecrawl_week_cap() == 40
            assert store.get_settings().search_schedule.weekly_credit_cap == 40

    def test_the_days_searches_are_refused_with_when_the_next_frees(self, client, hosted, small):
        give_a_cv_and_profile(ANA)
        searched(ANA, hours_ago=[20, 3])
        searched("ben", hours_ago=[1, 1, 1])  # another account's searches are its own
        send = as_account(client, ANA)
        refused = send("POST", "/intake/run", {"channels": ["board_search"]})
        assert refused.status_code == 429
        body = refused.json()["error"]
        assert body["code"] == "PLAN_LIMIT" and "2 searches in 24 hours" in body["message"] and "frees at" in body["message"]
        # The free channels aren't searches.
        assert send("POST", "/intake/run", {"channels": ["watchlist"]}).status_code == 200

    def test_a_search_older_than_a_day_has_freed(self, client, hosted, small):
        give_a_cv_and_profile(ANA)
        searched(ANA, hours_ago=[30, 3])
        assert as_account(client, ANA)("POST", "/intake/run", {"channels": ["board_search"]}).status_code == 200

    def test_a_schedule_counts_too_and_runs_the_free_channels_without_the_search(self, client, hosted, small):  # noqa: ARG002
        give_a_cv_and_profile(ANA)
        searched(ANA, hours_ago=[2, 1])
        with acting_for(ANA), transaction() as session:
            store = Store(session)
            with pytest.raises(ApiError) as only_search:
                store.start_runs(["board_search"], scheduled=True)
            assert only_search.value.code == "PLAN_LIMIT"
            assert list(store.start_runs(["board_search", "watchlist"], scheduled=True)) == ["watchlist"]

    def test_scheduled_and_manual_searches_both_count(self, client, hosted, small):  # noqa: ARG002
        give_a_cv_and_profile(ANA)
        with acting_for(ANA), transaction() as session:
            Store(session).start_runs(["board_search"], scheduled=True)
            session.execute(text("update intake_runs set status = 'done'"))
        send = as_account(client, ANA)
        assert send("POST", "/intake/run", {"channels": ["board_search"]}).status_code == 200
        with transaction(ANA) as session:
            session.execute(text("update intake_runs set status = 'done'"))
        assert send("POST", "/intake/run", {"channels": ["board_search"]}).json()["error"]["code"] == "PLAN_LIMIT"

    def test_self_hosted_searches_are_not_counted(self, client):
        searched(LOCAL, hours_ago=[1] * 20)
        assert as_account(client, None)("POST", "/intake/run", {"channels": ["board_search"]}).status_code == 200


@pytest.fixture
def redis():
    return fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)


def serper_guard(redis, who: str = ANA, **over) -> Guard:
    return Guard(redis, "serper", sleep=lambda _s: None, today=lambda: "2026-12-15", account=who, **over)


class TestTheSerperMonth:
    def test_past_the_month_the_account_is_refused_and_the_refusal_recorded(self, redis):
        g = serper_guard(redis)
        with provider_guard.month_caps({"serper": 3}):
            assert [g.take() for _ in range(4)] == ["ok", "ok", "ok", "plan_month"]
            assert g.used_this_month() == 3
        assert redis.get(f"wera-meter:month:serper:2026-12:{ANA}") == "3"
        assert g.refusals_today() == {"serper|month": 1}
        # Another account has its own month.
        with provider_guard.month_caps({"serper": 3}):
            assert serper_guard(redis, "ben").take() == "ok"

    def test_a_new_month_starts_again(self, redis):
        with provider_guard.month_caps({"serper": 1}):
            assert serper_guard(redis).take() == "ok"
            assert serper_guard(redis).take() == "plan_month"
            january = Guard(redis, "serper", today=lambda: "2027-01-01", account=ANA)
            assert january.take() == "ok"

    def test_a_call_given_back_or_refused_for_the_day_isnt_the_months(self, redis):
        from wera_agent.config import GuardConfig

        with provider_guard.month_caps({"serper": 5}):
            g = serper_guard(redis)
            assert g.take() == "ok"
            g.give_back()
            assert g.used_this_month() == 0
            spent = serper_guard(redis, config=GuardConfig(daily={"serper": 1}, stop_at=1.0))
            spent.count(1)
            assert spent.used_this_month() == 1
            assert spent.take() == "daily_budget" and spent.used_this_month() == 1

    def test_without_a_cap_pooled_or_the_platform_nothing_is_counted(self, redis):
        assert serper_guard(redis).take() == "ok"
        with provider_guard.month_caps({"serper": 0}):
            assert serper_guard(redis, pooled=True).take() == "ok"
            assert serper_guard(redis, PLATFORM).take() == "ok"
            assert serper_guard(redis, "cara").take() == "plan_month"
        with provider_guard.month_caps({"firecrawl": 0}):
            assert serper_guard(redis).take() == "ok"
        assert redis.get(f"wera-meter:month:serper:2026-12:{ANA}") is None

    @respx.mock
    def test_the_serper_client_stops_with_the_reason_and_sends_nothing(self, redis, outbound, monkeypatch):  # noqa: ARG002
        monkeypatch.setenv("SERPER_API_KEY", "k")
        get_settings.cache_clear()
        route = respx.post(serper.ENDPOINT).mock(return_value=httpx.Response(200, json=ORGANIC))
        with provider_guard.month_caps({"serper": 1}):
            client = serper.Serper(max_queries=30, sleep=lambda _s: None, guard=serper_guard(redis))
            assert client.search("a", gl="gb", hl="en")
            assert client.search("b", gl="gb", hl="en") is None
        assert client.stopped == "plan_month" and route.call_count == 1

    def test_the_plan_sets_the_cap_for_a_run(self, client, hosted, small):  # noqa: ARG002
        account()
        with acting_for(ANA), plans.provider_caps() as limits:
            assert limits.serper_per_month == 3 and provider_guard._month_caps.get() == {"serper": 3}
        with plans.provider_caps():  # the local account: no cap
            assert provider_guard._month_caps.get() is None

    @respx.mock(assert_all_called=False)
    def test_a_search_past_the_month_skips_serper_and_still_finishes(self, world, monkeypatch):  # noqa: F811
        monkeypatch.setattr(serper, "_from_cache", lambda _v: None)
        route = respx.post(serper.ENDPOINT).mock(return_value=httpx.Response(200, json=ORGANIC))
        world.redis.set(f"wera-meter:month:serper:{provider_guard._today()[:7]}:{LOCAL}", 10)
        with provider_guard.month_caps({"serper": 10}):
            out = world.run()
        assert route.call_count == 0
        assert out.short and "plan's Google searches for this month are used" in out.short
        assert not any(code == "SERPER_AUTH" for code, _ in out.errors)


class TestChangingAPlan:
    def test_set_plan_moves_the_plan_and_the_budget_it_set_and_audits(self, client, hosted):  # noqa: ARG002
        account()
        with transaction(LOCAL) as session:
            row = plans.set_plan(session, ANA, "pro", "stripe")
            assert (row.plan, row.plan_changed_at is not None) == ("pro", True)
        with transaction(ANA) as session:
            assert session.scalars(select(SettingsRow)).one().data["weeklyBudgetUsd"] == wera().plans["pro"].weekly_budget_usd
        with transaction(LOCAL) as session:
            [audit] = session.scalars(select(AdminAuditRow).where(AdminAuditRow.action == "plan.set")).all()
            assert (audit.actor, audit.target, audit.detail) == ("stripe", ANA, {"from": "beta", "to": "pro", "source": "stripe"})
            plans.set_plan(session, ANA, "pro", "stripe")  # no change, no audit row
            assert session.scalar(select(AdminAuditRow).where(AdminAuditRow.id > audit.id)) is None

    def test_a_budget_the_person_lowered_stays_theirs(self, client):  # noqa: ARG002
        account()
        with transaction(ANA) as session:
            row = session.scalars(select(SettingsRow)).one()
            row.data = {**row.data, "weeklyBudgetUsd": 0.25}
        with transaction(LOCAL) as session:
            plans.set_plan(session, ANA, "pro", "admin", actor=LOCAL)
        with transaction(ANA) as session:
            assert session.scalars(select(SettingsRow)).one().data["weeklyBudgetUsd"] == 0.25

    @pytest.mark.parametrize(("plan", "source", "code"), [("gold", "admin", "VALIDATION"), ("pro", "email", "VALIDATION")])
    def test_no_such_plan_or_source(self, client, plan, source, code):  # noqa: ARG002
        account()
        with transaction(LOCAL) as session, pytest.raises(ApiError) as bad:
            plans.set_plan(session, ANA, plan, source)
        assert bad.value.code == code

    def test_no_such_account(self, client):  # noqa: ARG002
        with transaction(LOCAL) as session, pytest.raises(ApiError) as bad:
            plans.set_plan(session, "nobody", "pro", "admin")
        assert bad.value.status == 404

    def test_a_new_account_starts_on_the_default(self, client):  # noqa: ARG002
        account()
        with transaction(LOCAL) as session:
            assert session.get(UserRow, ANA).plan == "beta"


class TestTheAdminRoute:
    def test_an_admin_changes_a_plan_and_it_is_audited(self, client):
        account()
        response = client.post(f"/admin/accounts/{ANA}/plan", json={"plan": "pro"}, headers=headers(None))
        assert response.status_code == 200, response.text
        assert response.json()["plan"] == "pro"
        overview = client.get("/admin/overview", headers=headers(None)).json()
        assert next(a for a in overview["accounts"] if a["id"] == ANA)["plan"] == "pro"
        assert overview["audit"][0]["action"] == "plan.set" and overview["audit"][0]["actor"] == LOCAL

    def test_an_unknown_plan_is_a_422(self, client):
        account()
        assert client.post(f"/admin/accounts/{ANA}/plan", json={"plan": "gold"}, headers=headers(None)).status_code == 422

    def test_an_ordinary_account_is_refused(self, client):
        account()
        response = client.post(f"/admin/accounts/{ANA}/plan", json={"plan": "pro"}, headers=headers("ben", "ben@example.com"))
        assert (response.status_code, response.json()["error"]["code"]) == (403, "NOT_ADMIN")

    def test_hosted_an_admin_needs_aal2(self, client, admins, hosted):  # noqa: F811
        account()
        path = f"/admin/accounts/{ANA}/plan"
        refused = client.post(path, json={"plan": "pro"}, headers=headers("boss", OWNER, aal="aal1"))
        assert (refused.status_code, refused.json()["error"]["code"]) == (403, "MFA_REQUIRED")
        assert client.post(path, json={"plan": "pro"}, headers=headers("boss", OWNER, aal="aal2")).status_code == 200
        with transaction(LOCAL) as session:
            assert session.get(UserRow, ANA).plan == "pro"
            actions = session.scalars(select(AdminAuditRow.actor).where(AdminAuditRow.action == "plan.set")).all()
            assert actions == ["boss"]


class TestYourPlan:
    def test_hosted_the_plan_and_what_is_used(self, client, hosted, small):  # noqa: ARG002
        give_a_cv_and_profile(ANA)
        searched(ANA, hours_ago=[1])
        body = as_account(client, ANA)("GET", "/account/plan").json()
        assert body["plan"] == "beta" and body["applies"] is True
        assert (body["scoresPerDay"], body["searchesPerDay"], body["searchesToday"], body["serperPerMonth"]) == (2, 2, 1, 3)
        assert body["weeklyBudgetUsd"] == 0.5 and body["firecrawlPerWeek"] == 40
        assert body.get("serperThisMonth") is None  # demo mode asks no Redis

    def test_self_hosted_no_plan_applies(self, client):
        body = client.get("/account/plan", headers={"Authorization": f"Bearer {TOKEN}"}).json()
        assert body["applies"] is False and body.get("searchesPerDay") is None


class TestErase:
    def test_the_month_meter_goes_with_the_account(self, migrated):  # noqa: ARG002
        account(ANA)
        account("ben")
        r = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
        for who in (ANA, "ben"):
            r.set(f"wera-meter:month:serper:2026-12:{who}", 4)
            r.hset("wera-meter:refused:2026-12-15", f"serper|{who}|month", 1)
        erase.erase_account(ANA, redis=r)
        assert r.get(f"wera-meter:month:serper:2026-12:{ANA}") is None
        assert r.get("wera-meter:month:serper:2026-12:ben") == "4"
        assert r.hkeys("wera-meter:refused:2026-12-15") == ["serper|ben|month"]
        assert "wera-meter:month:{provider}:{month}:{account}" in erase.REDIS_KEYS


class TestTheMigration:
    def test_existing_accounts_are_backfilled_to_beta(self):
        cfg = _config()
        command.upgrade(cfg, "0034")
        with transaction(LOCAL) as session:
            session.execute(
                text(
                    "insert into users (id, is_admin, created_at, role, email_verified) values ('old', false, 'x', 'user', false)"
                )
            )
        command.upgrade(cfg, "0035")
        with transaction(LOCAL) as session:
            assert session.execute(text("select plan, plan_changed_at from users where id = 'old'")).one() == ("beta", None)
        command.downgrade(cfg, "0034")
        command.upgrade(cfg, "head")

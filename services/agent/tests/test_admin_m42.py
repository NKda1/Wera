"""15 Dec (M42): admin roles, the second factor, the admin audit and the agent's request limit.

Roles come from ADMIN_EMAILS, granted and revoked, and only for an address the sign-in says is
confirmed. Hosted, an admin action needs `x-wera-aal: aal2` (the web app reads it from the Supabase
token). Every admin action writes an `admin_audit` row. The agent's own per-account limit answers 429
with Retry-After, and lets everything through when Redis isn't there.
"""

import fakeredis
import pytest
from sqlalchemy import select

from wera_agent import ratelimit
from wera_agent.config import wera
from wera_agent.db.models import AdminAuditRow, SettingsRow, UserRow
from wera_agent.db.session import transaction
from wera_agent.services.accounts import ensure_account, sync_admin_roles
from wera_agent.settings import get_settings
from wera_agent.tenancy import LOCAL

from .conftest import TOKEN

OWNER = "owner@example.com"


def headers(account: str | None, email: str | None = None, *, verified: bool = True, aal: str | None = None) -> dict[str, str]:
    out = {"Authorization": f"Bearer {TOKEN}"}
    if account:
        out["x-wera-user"] = account
    if email:
        out["x-wera-email"] = email
        out["x-wera-email-verified"] = "true" if verified else "false"
    if aal:
        out["x-wera-aal"] = aal
    return out


@pytest.fixture
def admins(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", OWNER)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setenv("WERA_HOSTED", "true")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def role_of(account: str) -> str | None:
    with transaction(LOCAL) as session:
        row = session.get(UserRow, account)
        return None if row is None else row.role


def audit_rows(action: str | None = None) -> list[AdminAuditRow]:
    with transaction(LOCAL) as session:
        query = select(AdminAuditRow).order_by(AdminAuditRow.id)
        return list(session.scalars(query if action is None else query.where(AdminAuditRow.action == action)))


class TestRolesFollowAdminEmails:
    def test_a_confirmed_admin_address_is_granted(self, client, admins):
        assert client.get("/settings", headers=headers("ana", OWNER)).status_code == 200
        assert role_of("ana") == "admin"
        grant = audit_rows("role.grant")
        assert [(r.target, r.detail["via"]) for r in grant] == [("ana", "sign-in")]

    def test_an_unconfirmed_admin_address_is_not(self, client, admins):
        assert client.get("/settings", headers=headers("mallory", OWNER, verified=False)).status_code == 200
        assert role_of("mallory") == "user"
        assert audit_rows("role.grant") == []

    def test_an_unconfirmed_address_doesnt_open_the_local_account_either(self, client, admins, monkeypatch):
        monkeypatch.setenv("WERA_ADMIN_LOCAL_ACCOUNT", "true")
        get_settings.cache_clear()
        assert client.get("/settings", headers=headers("mallory", OWNER, verified=False)).status_code == 200
        assert role_of("mallory") == "user"  # mallory's own, new account — not the local one
        with transaction(LOCAL) as session:
            assert session.get(UserRow, LOCAL).email is None

    def test_the_start_up_sync_grants_and_revokes(self, client, admins, monkeypatch):
        with transaction(LOCAL) as session:
            ensure_account(session, "ana", email=OWNER, email_verified=True)
            ensure_account(session, "ben", email="ben@example.com", email_verified=True)
        assert (role_of("ana"), role_of("ben")) == ("admin", "user")
        # The list changes between starts: ana is taken out, ben is put in.
        monkeypatch.setenv("ADMIN_EMAILS", "ben@example.com")
        get_settings.cache_clear()
        assert sync_admin_roles() == 2
        assert (role_of("ana"), role_of("ben")) == ("user", "admin")
        with transaction(LOCAL) as session:
            assert session.get(UserRow, "ana").is_admin is False  # kept in step for older readers
        revoked = audit_rows("role.revoke")
        assert [(r.actor, r.target, r.detail["via"]) for r in revoked] == [("system", "ana", "start")]
        # The local account stays the admin of its install, whatever the list says.
        assert role_of(LOCAL) == "admin"
        assert sync_admin_roles() == 0  # nothing left to change, nothing audited again

    def test_a_sign_in_after_removal_revokes_too(self, client, admins, monkeypatch):
        client.get("/settings", headers=headers("ana", OWNER))
        monkeypatch.setenv("ADMIN_EMAILS", "")
        get_settings.cache_clear()
        client.get("/settings", headers=headers("ana", OWNER))
        assert role_of("ana") == "user"


class TestAdminRoutesNeedTheRoleAndASecondFactor:
    def test_an_ordinary_account_is_refused(self, client):
        response = client.get("/admin/overview", headers=headers("ben", "ben@example.com"))
        assert (response.status_code, response.json()["error"]["code"]) == (403, "NOT_ADMIN")

    def test_hosted_an_admin_without_aal2_is_refused(self, client, admins, hosted, clearing_allowed):
        for method, path in (("GET", "/admin/overview"), ("POST", "/jobs/clear"), ("GET", "/jobs/clear")):
            response = client.request(method, path, headers=headers("ana", OWNER, aal="aal1"))
            assert (response.status_code, response.json()["error"]["code"]) == (403, "MFA_REQUIRED"), path
        assert audit_rows("jobs.clear") == []

    def test_hosted_an_admin_with_aal2_is_let_in(self, client, admins, hosted):
        response = client.get("/admin/overview", headers=headers("ana", OWNER, aal="aal2"))
        assert response.status_code == 200, response.text
        body = response.json()
        assert any(a["id"] == "ana" and a["role"] == "admin" for a in body["accounts"])
        # Demo mode asks no Redis: the providers say why rather than failing the page.
        assert "providers" not in body and "Demo mode" in body["providersNote"]
        assert body["audit"][0]["action"] == "role.grant"

    def test_self_hosted_the_local_account_needs_no_second_factor(self, client):
        assert client.get("/admin/overview", headers=headers(None)).status_code == 200


class TestEveryAdminActionIsAudited:
    def test_clearing_jobs(self, client, clearing_allowed):
        response = client.post("/jobs/clear", headers=headers(None))
        assert response.status_code == 200
        [row] = audit_rows("jobs.clear")
        assert (row.actor, row.target) == (LOCAL, LOCAL)
        assert row.detail == response.json()

    def test_the_preview_is_not_an_action(self, client, clearing_allowed):
        assert client.get("/jobs/clear", headers=headers(None)).status_code == 200
        assert audit_rows("jobs.clear") == []

    def test_setting_an_accounts_budget(self, client):
        client.get("/settings", headers=headers("ben"))
        response = client.post("/admin/accounts/ben/budget", json={"weeklyBudgetUsd": 4}, headers=headers(None))
        assert response.status_code == 200, response.text
        assert response.json()["adminBudgetUsd"] == 4
        with transaction("ben") as session:
            data = session.scalars(select(SettingsRow)).one().data
            assert (data["adminWeeklyBudgetUsd"], data["weeklyBudgetUsd"]) == (4, 4)
        [row] = audit_rows("budget.set")
        assert (row.actor, row.target, row.detail) == (LOCAL, "ben", {"from": None, "to": 4})
        # Back to the platform's.
        client.post("/admin/accounts/ben/budget", json={"weeklyBudgetUsd": None}, headers=headers(None))
        with transaction("ben") as session:
            data = session.scalars(select(SettingsRow)).one().data
            assert "adminWeeklyBudgetUsd" not in data
            assert data["weeklyBudgetUsd"] <= wera().weekly_budget_usd
        assert len(audit_rows("budget.set")) == 2

    def test_a_budget_for_no_account_is_a_404_and_audits_nothing(self, client):
        response = client.post("/admin/accounts/nobody/budget", json={"weeklyBudgetUsd": 4}, headers=headers(None))
        assert response.status_code == 404
        assert audit_rows("budget.set") == []


class TestTheAgentsRequestLimit:
    @pytest.fixture
    def small(self, monkeypatch):
        monkeypatch.setattr(wera(), "ratelimit", wera().ratelimit.model_copy(update={"per_minute": 3}))

    def test_over_the_limit_is_a_429_with_retry_after(self, client, small, monkeypatch):
        fake = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
        monkeypatch.setattr(ratelimit, "_client", lambda: fake)
        codes = [client.get("/nav", headers=headers("ana")).status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        refused = client.get("/nav", headers=headers("ana"))
        assert refused.json()["error"]["code"] == "RATE_LIMITED"
        assert 1 <= int(refused.headers["retry-after"]) <= 60
        # Per account: ben has his own window.
        assert client.get("/nav", headers=headers("ben")).status_code == 200

    def test_the_window_slides(self, small):
        fake = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
        start = 1_000_040.0  # 20 s into a minute (16,667 minutes in)
        assert [ratelimit.check("ana", redis=fake, now=start) for _ in range(3)] == [None, None, None]
        assert ratelimit.check("ana", redis=fake, now=start) is not None
        # 50 s into the next minute, last minute's 4 still weigh 4 * (1 - 50/60) < 1.
        assert ratelimit.check("ana", redis=fake, now=start + 90) is None

    def test_without_redis_everything_passes(self, client, small):
        # The suite's REDIS_URL serves nothing, and demo mode asks no Redis at all.
        assert {client.get("/nav", headers=headers("ana")).status_code for _ in range(6)} == {200}

    def test_a_redis_that_fails_mid_count_lets_the_request_through(self, small, monkeypatch):
        class Broken:
            def pipeline(self, **_):
                raise ConnectionError("gone")

        monkeypatch.setattr(ratelimit, "_down_until", [0.0])
        assert ratelimit.check("ana", redis=Broken()) is None

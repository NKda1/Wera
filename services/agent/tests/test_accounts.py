"""Phase 3 M2: accounts. One account never sees or changes another's data.

The local account is the self-hosted install. `ana` and `ben` stand in for two hosted accounts,
named the way the web app names them: in the `x-wera-user` header, behind the service token.
"""

import pytest
from sqlalchemy import select

from wera_agent.clock import iso, now_ms
from wera_agent.db.models import JobRow, LlmCallRow, MasterCvRow, ProfileRow, SettingsRow, UserRow
from wera_agent.db.session import owned, transaction
from wera_agent.llm.pricing import spent_this_week_usd
from wera_agent.schemas.jobs import Job, JobSource, Location
from wera_agent.services.accounts import ensure_account
from wera_agent.services.store import save_job
from wera_agent.settings import get_settings
from wera_agent.tenancy import LOCAL

from .conftest import TOKEN


def as_account(client, account: str | None):
    """Requests from one account: the service token, and the account's name when given."""
    headers = {"Authorization": f"Bearer {TOKEN}"}
    if account is not None:
        headers["x-wera-user"] = account

    def send(method: str, path: str, body=None):
        return client.request(method, path, json=body, headers=headers)

    return send


def give_a_cv_and_profile(account: str) -> None:
    """A test account with the local demo's CV and search profile, as an import would leave it."""
    with transaction(LOCAL) as session:
        cv = session.scalars(select(MasterCvRow).order_by(MasterCvRow.version.desc()).limit(1)).first()
        profile = owned(session, ProfileRow)
        cv_data, cv_version, profile_data = dict(cv.data), cv.version, dict(profile.data)
    with transaction(account) as session:
        ensure_account(session, account)
        session.add(MasterCvRow(user_id=account, version=cv_version, data=cv_data, saved_at=iso(now_ms())))
        session.add(ProfileRow(user_id=account, data=profile_data))


def job_ids(client, account: str | None) -> list[str]:
    response = as_account(client, account)("GET", "/jobs?status=new")
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


def add_job(account: str, job_id: str, dedupe: str) -> None:
    """A real saved job for `account`, in the account's own session, built the way the intake saves one."""
    at = iso(now_ms())
    job = Job.model_validate(
        {
            "id": job_id,
            "dedupe_key": dedupe,
            "title": "Analyst",
            "company": "Acme",
            "location": Location(city="London", country="GB", raw="London"),
            "remote": None,
            "description_md": "Analyse things. " * 30,
            "description_status": "full",
            "apply_url": "https://example.com/job",
            "sources": [JobSource(channel="board_search", detail="example.com", seen_at=at)],
            "language": "en",
            "first_seen": at,
            "last_seen": at,
            "status": "new",
        }
    )
    with transaction(account) as session:
        save_job(session, job)


class TestTheLocalAccountIsUnchanged:
    def test_a_request_with_no_name_is_the_local_account(self, client):
        assert job_ids(client, None) == job_ids(client, LOCAL)
        assert job_ids(client, LOCAL)  # the demo backlog is there


class TestOneAccountCannotSeeAnother:
    def test_a_new_account_starts_with_no_jobs(self, client):
        give_a_cv_and_profile("ana")
        assert job_ids(client, LOCAL)
        assert job_ids(client, "ana") == []

    def test_a_job_of_another_account_is_not_found_by_id(self, client):
        local_job = job_ids(client, LOCAL)[0]
        response = as_account(client, "ana")("GET", f"/jobs/{local_job}")
        assert response.status_code == 404

    def test_two_accounts_can_hold_the_same_posting(self, client):
        """The same job, found by two accounts: each has its own row, and neither overwrites the other."""
        give_a_cv_and_profile("ana")
        give_a_cv_and_profile("ben")
        add_job("ana", "job-shared", "same:posting")
        add_job("ben", "job-shared", "same:posting")
        with transaction() as session:
            # Every account's rows: the one opt-out from the account scope, for a system query.
            rows = session.scalars(select(JobRow).where(JobRow.id == "job-shared").execution_options(all_accounts=True)).all()
            assert sorted(row.user_id for row in rows) == ["ana", "ben"]

    def test_a_job_is_listed_only_for_the_account_that_has_it(self, client):
        give_a_cv_and_profile("ana")
        add_job("ana", "job-ana", "ana:posting")
        with transaction("ana") as session:
            assert [row.id for row in session.scalars(select(JobRow)).all()] == ["job-ana"]
        with transaction("ben") as session:
            assert session.scalars(select(JobRow)).all() == []
        with transaction(LOCAL) as session:
            assert "job-ana" not in [row.id for row in session.scalars(select(JobRow)).all()]


class TestAccountsHaveTheirOwnSettingsAndSpend:
    def test_a_new_account_is_provisioned_with_its_own_settings(self, client):
        assert as_account(client, "ana")("GET", "/settings").status_code == 200
        with transaction("ana") as session:
            assert owned(session, SettingsRow) is not None
        with transaction(LOCAL) as session:
            assert owned(session, SettingsRow) is not None

    def test_spend_is_counted_per_account(self, client):
        with transaction() as session:
            ensure_account(session, "ana")
            session.add(LlmCallRow(user_id=LOCAL, task="fit.score", tier="scoring", model="m", cost_usd=4.5, called_at=iso(now_ms()), ok=True))
        with transaction("ana") as session:
            assert spent_this_week_usd(session, now_ms()) == 0
        with transaction(LOCAL) as session:
            assert spent_this_week_usd(session, now_ms()) == 4.5


class TestClearingIsForAnAdminOnly:
    def test_an_ordinary_account_may_not_clear(self, client, clearing_allowed):
        response = as_account(client, "ana")("POST", "/jobs/clear")
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "NOT_ADMIN"
        assert job_ids(client, LOCAL)  # the local account's jobs were not touched

    def test_the_local_admin_may_clear_its_own_jobs(self, client, clearing_allowed):
        response = as_account(client, None)("POST", "/jobs/clear")
        assert response.status_code == 200
        assert job_ids(client, LOCAL) == []

    def test_clearing_stays_off_when_the_config_says_so(self, client):
        response = as_account(client, None)("POST", "/jobs/clear")
        assert response.json()["error"]["code"] == "CLEAR_JOBS_OFF"


class TestHostedRequestsSayWhoTheyAre:
    def test_a_hosted_request_with_no_name_is_refused(self, client, monkeypatch):
        monkeypatch.setenv("WERA_HOSTED", "true")
        get_settings.cache_clear()
        try:
            response = as_account(client, None)("GET", "/jobs")
            assert response.status_code == 401
            assert response.json()["error"]["code"] == "NO_ACCOUNT"
        finally:
            get_settings.cache_clear()

    @pytest.mark.parametrize("bad", ["_platform", "has spaces", "-leading", "x" * 65, "a/b"])
    def test_an_account_id_that_is_not_valid_is_refused(self, client, bad):
        response = as_account(client, bad)("GET", "/jobs")
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "BAD_ACCOUNT"


class TestScheduledWorkIsPerAccount:
    def test_an_account_is_scheduled_only_when_it_switched_the_pass_on(self, client):
        from wera_agent.services.accounts import account_ids, scheduled_for

        give_a_cv_and_profile("ana")
        assert "ana" in account_ids()
        assert scheduled_for("ana", "scheduledIntake") is False
        with transaction("ana") as session:
            row = owned(session, SettingsRow)
            row.data = {**row.data, "scheduledIntake": True}
        assert scheduled_for("ana", "scheduledIntake") is True
        assert scheduled_for("ben", "scheduledIntake") is False  # ben has no account at all


class TestTheAdminClaim:
    def request_as(self, client, account: str, email: str):
        headers = {"Authorization": f"Bearer {TOKEN}", "x-wera-user": account, "x-wera-email": email}
        return client.request("GET", "/settings", headers=headers)

    def test_a_configured_admin_email_is_admin_on_first_sign_in(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_EMAILS", "Owner@Example.com, other@example.com")
        get_settings.cache_clear()
        try:
            self.request_as(client, "ana", "owner@example.com")
            with transaction(LOCAL) as session:
                row = session.get(UserRow, LOCAL)
                assert (row.is_admin, row.email) == (True, "owner@example.com")
                assert session.get(UserRow, "ana") is None  # the admin's sign-in is the local account
        finally:
            get_settings.cache_clear()

    def test_any_other_email_is_an_ordinary_account(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_EMAILS", "owner@example.com")
        get_settings.cache_clear()
        try:
            self.request_as(client, "ben", "stranger@example.com")
            with transaction(LOCAL) as session:
                assert session.get(UserRow, "ben").is_admin is False
        finally:
            get_settings.cache_clear()


class TestAnAdminSignInIsTheLocalAccount:
    def test_the_admin_sees_the_data_already_in_the_local_account(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_EMAILS", "owner@example.com")
        get_settings.cache_clear()
        try:
            headers = {"Authorization": f"Bearer {TOKEN}", "x-wera-user": "supabase-uuid-123", "x-wera-email": "owner@example.com"}
            response = client.get("/jobs?status=new", headers=headers)
            assert response.status_code == 200
            assert [item["id"] for item in response.json()["items"]] == job_ids(client, LOCAL)
        finally:
            get_settings.cache_clear()

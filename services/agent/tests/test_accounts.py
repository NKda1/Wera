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
            session.add(
                LlmCallRow(
                    user_id=LOCAL, task="fit.score", tier="scoring", model="m", cost_usd=4.5, called_at=iso(now_ms()), ok=True
                )
            )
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
        # 15 Dec (M42): the address grants admin only when the sign-in says it is confirmed.
        headers = {
            "Authorization": f"Bearer {TOKEN}",
            "x-wera-user": account,
            "x-wera-email": email,
            "x-wera-email-verified": "true",
        }
        return client.request("GET", "/settings", headers=headers)

    def test_a_configured_admin_email_is_admin_on_first_sign_in(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_EMAILS", "Owner@Example.com, other@example.com")
        get_settings.cache_clear()
        try:
            self.request_as(client, "ana", "owner@example.com")
            with transaction(LOCAL) as session:
                row = session.get(UserRow, "ana")  # the admin's own account, not the local one (1 Dec)
                assert (row.role, row.is_admin, row.email) == ("admin", True, "owner@example.com")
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


class TestAnAdminSignInIsTheLocalAccountOnlyWhenAsked:
    HEADERS = {
        "Authorization": f"Bearer {TOKEN}",
        "x-wera-user": "supabase-uuid-123",
        "x-wera-email": "owner@example.com",
        "x-wera-email-verified": "true",
    }

    def test_with_the_switch_the_admin_sees_the_data_already_in_the_local_account(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_EMAILS", "owner@example.com")
        monkeypatch.setenv("WERA_ADMIN_LOCAL_ACCOUNT", "true")
        get_settings.cache_clear()
        try:
            response = client.get("/jobs?status=new", headers=self.HEADERS)
            assert response.status_code == 200
            assert [item["id"] for item in response.json()["items"]] == job_ids(client, LOCAL)
        finally:
            get_settings.cache_clear()

    def test_without_it_the_admin_is_their_own_account(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_EMAILS", "owner@example.com")
        get_settings.cache_clear()
        try:
            assert client.get("/settings", headers=self.HEADERS).status_code == 200  # a new account has no jobs screen yet
            with transaction(LOCAL) as session:
                assert session.get(UserRow, "supabase-uuid-123").is_admin is True
        finally:
            get_settings.cache_clear()


class TestWorkOnAnotherThreadKeepsItsAccount:
    """2 Dec: a search's scores ran on a `ThreadPoolExecutor`, whose threads start as `local`, so on
    Supabase they were written for the wrong account and failed their foreign key."""

    def test_a_pool_thread_acts_for_the_account_that_handed_the_work_over(self):
        from concurrent.futures import ThreadPoolExecutor

        from wera_agent.tenancy import acting_for, carried, current_user

        with acting_for("ana"), ThreadPoolExecutor(max_workers=2) as pool:
            assert pool.submit(current_user).result() == LOCAL  # the trap: a bare pool forgets
            assert [f.result() for f in [pool.submit(carried(current_user)) for _ in range(4)]] == ["ana"] * 4
            assert list(pool.map(carried(current_user), [])) == []

    def test_a_score_written_on_a_pool_thread_belongs_to_the_account(self, client):  # noqa: ARG002 — the database
        from concurrent.futures import ThreadPoolExecutor

        from wera_agent.tenancy import acting_for, carried

        give_a_cv_and_profile("ana")

        def write() -> None:
            with transaction() as session:
                session.add(
                    LlmCallRow(
                        task="fit.score", tier="scoring", model="pool-thread", cost_usd=0.0, called_at=iso(now_ms()), ok=True
                    )
                )

        with acting_for("ana"), ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(carried(write)).result()
        with transaction(LOCAL) as session:
            owners = session.scalars(
                select(LlmCallRow.user_id).where(LlmCallRow.model == "pool-thread").execution_options(all_accounts=True)
            ).all()
        assert owners == ["ana"]


class TestARunLeftRunningIsSettledOnStart:
    def test_every_accounts_orphaned_run_is_failed_with_a_reason(self, client, monkeypatch):  # noqa: ARG002 — the database
        # 2 Dec: a search whose task crashed stayed "running" for ever and blocked the next one.
        from wera_agent.db.models import IntakeRunRow
        from wera_agent.main import settle_orphaned_runs

        monkeypatch.setenv("WERA_DEMO_MODE", "false")
        get_settings.cache_clear()
        try:
            give_a_cv_and_profile("ana")
            started = iso(now_ms() - 60_000)
            with transaction("ana") as session:
                session.add(IntakeRunRow(id="run-orphan", channel="board_search", status="running", started_at=started))
                session.add(
                    IntakeRunRow(id="run-over", channel="watchlist", status="succeeded", started_at=started, finished_at=started)
                )
            assert settle_orphaned_runs() == 1
            with transaction("ana") as session:
                orphan, over = session.get(IntakeRunRow, "run-orphan"), session.get(IntakeRunRow, "run-over")
                assert (orphan.status, orphan.errors[-1]["code"], orphan.settled) == ("failed", "INTERRUPTED", True)
                assert orphan.finished_at is not None and over.status == "succeeded"
        finally:
            get_settings.cache_clear()


class TestANewAccountsFirstSteps:
    """19 Dec (live beta): what a brand-new hosted account meets on its first visit."""

    def test_a_new_account_can_read_its_first_cv(self, client):
        from .test_cv_import import SAMPLE

        res = as_account(client, "cleo")("POST", "/cv/parse", {"text": SAMPLE})
        assert res.status_code == 200, res.text
        assert res.json()["cv"]["person"]["name"] == "Ada Whitfield"

    def test_a_first_sign_in_that_races_another_request_finds_the_row_it_lost_to(self, client, monkeypatch):  # noqa: ARG002 — the database
        # Two of the account's first requests arrive together: both look, find no row, and both insert. The
        # one that loses the race must carry on with the row the other one wrote, not fail with a 500.
        with transaction(LOCAL) as session:
            ensure_account(session, "dora", email="dora@example.com")
        real_get = type(session).get
        looked = []

        def stale_get(self, entity, ident, *a, **kw):
            if entity is UserRow and ident == "dora" and not looked:
                looked.append(True)
                return None
            return real_get(self, entity, ident, *a, **kw)

        monkeypatch.setattr(type(session), "get", stale_get)
        with transaction(LOCAL) as session:
            row = ensure_account(session, "dora", email="dora@example.com", email_verified=True)
            assert row.id == "dora"
            assert row.email_verified is True

    def test_a_new_account_that_has_never_searched_sees_its_jobs_screen(self, client):
        give_a_cv_and_profile("eli")
        send = as_account(client, "eli")
        meta = send("GET", "/jobs/meta")
        assert meta.status_code == 200, meta.text
        assert all(c["stats"] == "not run yet" for c in meta.json()["channels"] if c["channel"] == "board_search")
        assert send("GET", "/intake/estimate?channels=watchlist").status_code == 200

    def test_a_new_account_can_list_the_countries_it_may_search(self, client):
        # Onboarding asks "Where are you based?" before any profile exists.
        res = as_account(client, "finn")("GET", "/places")
        assert res.status_code == 200, res.text
        codes = {p["code"] for p in res.json()}
        assert {"GB", "US", "CA", "DE"} <= codes


class TestStartingFreshOnANewCv:
    """20 Dec (the user's ruling): the first search comes from the CV just uploaded. A fresh start kept
    the role families ticked for the previous CV, so a finance CV's first search brought data jobs."""

    def test_a_fresh_start_clears_the_profile_and_the_role_families_and_keeps_the_rest(self, client):
        from .test_cv_import import SAMPLE

        give_a_cv_and_profile("hana")
        send = as_account(client, "hana")
        assert (
            send(
                "PUT", "/persona", {"families": ["software", "data"], "countries": ["GB"], "seniority": ["graduate"]}
            ).status_code
            == 200
        )
        cv = send("POST", "/cv/parse", {"text": SAMPLE}).json()["cv"]

        assert send("PUT", "/cv?replace=true&fresh=true", cv).status_code == 200

        assert send("GET", "/profile").json()["error"]["code"] == "NOT_SEEDED"
        answers = send("GET", "/persona").json()
        assert answers["families"] == []
        assert answers["countries"] == ["GB"]
        assert answers["seniority"] == ["graduate"]

    def test_keeping_the_jobs_on_a_new_cv_keeps_the_profile(self, client):
        from .test_cv_import import SAMPLE

        give_a_cv_and_profile("ivo")
        send = as_account(client, "ivo")
        cv = send("POST", "/cv/parse", {"text": SAMPLE}).json()["cv"]
        assert send("PUT", "/cv?replace=true&fresh=false", cv).status_code == 200
        assert send("GET", "/profile").status_code == 200

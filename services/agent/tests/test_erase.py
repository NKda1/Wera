"""15 Dec (M43): an account erased, and exported, whole.

Two hosted accounts, `ana` and `ben`, each get a row in every `ACCOUNT_OWNED` table (and `kv`, `users`,
`provider_calls_daily`, `match_queue`), and Redis keys of every kind `erase.REDIS_KEYS` lists. Erasing
`ana` leaves nothing of hers and all of `ben`'s; exporting `ben` gives every table and only his rows.
"""

import io
import json
import zipfile
from datetime import date

import fakeredis
import pytest
from sqlalchemy import Boolean, Date, Float, Integer, MetaData, Table, func, insert, inspect, select, text

from wera_agent.db.models import (
    AccountWatchRow,
    ApplicationRow,
    Base,
    CompanyRow,
    DocumentRow,
    FitReportRow,
    IntakeRunRow,
    JobRow,
    KvRow,
    UserRow,
)
from wera_agent.db.session import ACCOUNT_OWNED, transaction
from wera_agent.errors import ApiError
from wera_agent.services import erase
from wera_agent.tenancy import LOCAL

from .conftest import POSTGRES_URL, TOKEN

ANA, BEN = "ana", "ben"
DAY = "2026-12-15"
OWNED = {model.__table__ for model in ACCOUNT_OWNED}
# Overrides by table, so the foreign keys between them hold. Everything else is filled by type.
KEYS = {
    JobRow.__table__.name: {"id": "j1"},
    FitReportRow.__table__.name: {"job_id": "j1"},
    ApplicationRow.__table__.name: {"job_id": "j1"},
    AccountWatchRow.__table__.name: {"vendor": "greenhouse", "token": "acme"},
    IntakeRunRow.__table__.name: {},
}


def _value(column, account: str):
    kind = column.type
    if isinstance(kind, Boolean):
        return False
    if isinstance(kind, Integer):
        return 1
    if isinstance(kind, Float):
        return 0.5
    if isinstance(kind, Date):
        return date(2026, 12, 1)
    if column.type.__class__.__name__ in ("_Json", "JSON", "JSONB"):
        return {}
    return f"{account}-{column.name}"[: getattr(kind, "length", None) or 200]


def _row(table, account: str, owner: str = "user_id") -> dict:
    """A row of `table` for `account`: every required column filled."""
    row = {}
    for column in table.columns:
        if column.primary_key and column.autoincrement is True and isinstance(column.type, Integer):
            continue
        if not column.primary_key and (column.nullable or column.default is not None or column.server_default is not None):
            continue
        row[column.name] = _value(column, account)
    row[owner] = account
    if table.name == ApplicationRow.__table__.name:
        row["id"] = f"app-{account}"
    if table.name == DocumentRow.__table__.name:
        row["application_id"] = f"app-{account}"
    if table.name == IntakeRunRow.__table__.name:
        row["id"] = f"run-{account}"
    row.update(KEYS.get(table.name, {}))
    return row


def fill(account: str) -> None:
    """A row in every table WERA keeps for an account."""
    with transaction(account) as session:
        session.add(UserRow(id=account, email=f"{account}@example.com", is_admin=False, created_at="2026-12-01T00:00:00.000Z"))
        session.flush()
        if session.get(CompanyRow, ("greenhouse", "acme")) is None:
            session.add(CompanyRow(vendor="greenhouse", token="acme", name="Acme", source="manual"))
            session.flush()
        for table in Base.metadata.sorted_tables:
            if table in OWNED:
                session.execute(insert(table).values(**_row(table, account)))
        session.add(KvRow(user_id=account, key="cv_imported_at", value="2026-12-01"))
        # `provider_calls_daily`, `match_queue`, and M44's `job_runs`: whatever names an account.
        for table in erase.ACCOUNT_COLUMN:
            session.execute(insert(table).values(**_row(table, account, owner="account")))
        if inspect(session.connection()).has_table("admin_audit"):
            audit = Table("admin_audit", MetaData(), autoload_with=session.connection())
            session.execute(
                insert(audit).values(at="2026-12-15T00:00:00.000Z", actor=account, action="jobs.clear", target=account, detail={})
            )


def counts(account: str) -> dict[str, int]:
    """Rows `account` has in each table, `users` and the account-column tables included."""
    out = {}
    with transaction(account) as session:
        everyone = {"all_accounts": True}
        for table in OWNED:
            out[table.name] = session.scalar(
                select(func.count()).select_from(table).where(table.c.user_id == account).execution_options(**everyone)
            )
        out["kv"] = session.scalar(
            select(func.count()).select_from(KvRow).where(KvRow.user_id == account).execution_options(**everyone)
        )
        for table in erase.ACCOUNT_COLUMN:
            out[table.name] = session.scalar(select(func.count()).select_from(table).where(table.c.account == account))
        out["users"] = session.scalar(select(func.count()).select_from(UserRow).where(UserRow.id == account))
    return out


def give_redis(r, account: str) -> None:
    r.set(f"wera-meter:account:serper:{DAY}:{account}", 4)
    r.sadd(f"wera-meter:active:serper:{DAY}", account)
    r.sadd(f"wera-meter:pooled:reed:{DAY}", account)
    r.hset(f"wera-meter:refused:{DAY}", f"serper|{account}|daily", 1)
    r.hset(f"wera-meter:refused:{DAY}", f"reed|{account}|account", 2)
    r.set(f"wera:person:run-{account}", json.dumps({"ip": "1.2.3.4", "user_agent": "x"}))
    r.sadd(f"wera:hunt:run-{account}", "k")
    r.set(f"wera:rl:agent:{account}:29000000", 3)
    r.set(f"wera:rl:api:account:{account}:29000000", 3)


def redis_mentions(r, account: str) -> list[str]:
    found = [key for key in r.scan_iter() if account in key]
    for key in r.scan_iter(match="wera-meter:*"):
        kind = r.type(key)
        if kind == "set" and r.sismember(key, account):
            found.append(key)
        if kind == "hash" and any(f"|{account}|" in name for name in r.hkeys(key)):
            found.append(key)
    return found


@pytest.fixture
def two_accounts(migrated):  # noqa: ARG001 — the schema
    fill(ANA)
    fill(BEN)
    r = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
    give_redis(r, ANA)
    give_redis(r, BEN)
    return r


class TestErase:
    def test_every_table_has_a_row_for_each_account_before(self, two_accounts):  # noqa: ARG002
        for account in (ANA, BEN):
            assert all(n >= 1 for n in counts(account).values()), counts(account)

    def test_nothing_of_the_account_is_left_and_the_other_is_untouched(self, two_accounts):
        before = counts(BEN)
        done = erase.erase_account(ANA, redis=two_accounts)
        assert all(n == 0 for n in counts(ANA).values()), counts(ANA)
        assert counts(BEN) == before
        assert set(done.rows) >= {model.__tablename__ for model in ACCOUNT_OWNED} | {"kv", "users"}
        assert done.job_ids == ["ana-job_id", "j1"]  # the job, and the one its decision names

    def test_its_redis_keys_go_and_the_others_stay(self, two_accounts):
        erase.erase_account(ANA, redis=two_accounts)
        assert redis_mentions(two_accounts, ANA) == []
        assert len(redis_mentions(two_accounts, BEN)) == 8
        assert sorted(two_accounts.hkeys(f"wera-meter:refused:{DAY}")) == [f"reed|{BEN}|account", f"serper|{BEN}|daily"]

    def test_the_audit_keeps_the_rows_without_the_account(self, two_accounts):  # noqa: ARG002
        erase.erase_account(ANA, redis=two_accounts)
        with transaction(LOCAL) as session:
            if not inspect(session.connection()).has_table("admin_audit"):
                pytest.skip("admin_audit (M42) isn't migrated here")
            audit = Table("admin_audit", MetaData(), autoload_with=session.connection())
            rows = session.execute(select(audit.c.actor, audit.c.target, audit.c.action)).all()
        assert all(ANA not in (actor, target) for actor, target, _ in rows)
        assert ("erased", "erased", "jobs.clear") in rows
        assert any(action == "account.erased" for _, _, action in rows)
        assert any(actor == BEN for actor, _, _ in rows)

    @pytest.mark.skipif(not POSTGRES_URL, reason="Supabase's auth.users is Postgres only")
    def test_the_supabase_sign_in_goes_too(self, migrated):  # noqa: ARG002
        """A stand-in for Supabase's `auth.users`, made here and dropped after."""
        account = "5b0c6d1e-1f2a-4b3c-8d4e-5f6a7b8c9d0e"
        with transaction(LOCAL) as session:
            session.execute(text("create schema if not exists auth"))
            session.execute(text("create table if not exists auth.users (id uuid primary key)"))
            session.execute(text("insert into auth.users (id) values (cast(:id as uuid)), (gen_random_uuid())"), {"id": account})
        try:
            fill(account)
            done = erase.erase_account(account, redis=fakeredis.FakeRedis(decode_responses=True))
            assert done.auth_user is True
            with transaction(LOCAL) as session:
                assert session.scalar(text("select count(*) from auth.users")) == 1
        finally:
            with transaction(LOCAL) as session:
                session.execute(text("drop schema auth cascade"))

    def test_no_sign_in_is_deleted_off_supabase(self, two_accounts):
        assert erase.erase_account(ANA, redis=two_accounts).auth_user is False

    @pytest.mark.parametrize("account", [LOCAL, "_platform"])
    def test_the_local_account_is_refused(self, migrated, account):  # noqa: ARG002
        with pytest.raises(ApiError) as refused:
            erase.erase_account(account, redis=fakeredis.FakeRedis(decode_responses=True))
        assert refused.value.code == "LOCAL_ACCOUNT"


class TestExport:
    def test_every_table_and_only_the_accounts_rows(self, two_accounts):  # noqa: ARG002
        archive = zipfile.ZipFile(io.BytesIO(erase.export_zip(BEN)))
        names = set(archive.namelist())
        expected = {f"{table.name}.json" for table in (*OWNED, *erase.ACCOUNT_COLUMN)} | {
            "kv.json",
            "users.json",
        }
        assert expected <= names
        assert "README.txt" in names
        for name in expected:
            rows = json.loads(archive.read(name))
            assert rows, name
            for row in rows:
                owner = row.get("user_id", row.get("account", row.get("id")))
                assert owner == BEN, (name, row)
                assert ANA not in json.dumps(row), (name, row)


class TestRoutes:
    def as_ana(self, client, method: str, path: str, body=None):
        headers = {"Authorization": f"Bearer {TOKEN}", "x-wera-user": ANA}
        return client.request(method, path, json=body, headers=headers)

    def test_delete_needs_the_typed_word(self, client):
        assert self.as_ana(client, "DELETE", "/account", {"confirm": "yes"}).status_code == 422
        assert self.as_ana(client, "DELETE", "/account").status_code == 422

    def test_delete_erases_the_account(self, client, monkeypatch):
        monkeypatch.setattr(erase, "_connect_redis", lambda: None)
        assert self.as_ana(client, "GET", "/settings").status_code == 200  # provisions ana
        response = self.as_ana(client, "DELETE", "/account", {"confirm": "DELETE"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["rows"]["users"] == 1 and body["rows"]["settings"] == 1
        assert body["authUser"] is False
        assert all(n == 0 for n in counts(ANA).values())

    def test_the_local_account_cannot_delete_itself(self, client):
        response = client.request("DELETE", "/account", json={"confirm": "DELETE"})
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "LOCAL_ACCOUNT"

    def test_export_is_a_zip(self, client):
        assert self.as_ana(client, "GET", "/settings").status_code == 200
        response = self.as_ana(client, "GET", "/account/export")
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/zip"
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        assert json.loads(archive.read("users.json"))[0]["id"] == ANA

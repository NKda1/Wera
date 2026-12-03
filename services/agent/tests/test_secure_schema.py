"""`migrate.secure_public_schema` (1 Dec): every table in `public` closed to Supabase's API roles.

On SQLite, and on a Postgres without Supabase's roles, it does nothing. Where `anon` and
`authenticated` exist (a Supabase project, or a local cluster that has them), it switches RLS on
and leaves those roles no grants, including on tables made after it ran.
"""

import os

import pytest

from wera_agent.db.session import engine
from wera_agent.main import ensure_database
from wera_agent.migrate import API_ROLES, secure_public_schema

POSTGRES_URL = os.environ.get("WERA_TEST_DATABASE_URL")
needs_postgres = pytest.mark.skipif(not POSTGRES_URL, reason="needs WERA_TEST_DATABASE_URL (the Postgres lane)")


def _api_roles_exist() -> bool:
    with engine().connect() as conn:
        found = conn.exec_driver_sql("select count(*) from pg_roles where rolname = any(%(r)s)", {"r": list(API_ROLES)}).scalar()
    return found == len(API_ROLES)


def test_sqlite_has_nobody_to_close_the_tables_to():
    if POSTGRES_URL:
        pytest.skip("the SQLite lane")
    ensure_database()
    with engine().begin() as conn:
        assert secure_public_schema(conn) == []


@needs_postgres
def test_on_supabase_every_table_gets_rls_and_the_api_roles_no_grants():
    ensure_database()
    if not _api_roles_exist():
        pytest.skip("this Postgres has no anon/authenticated roles (only Supabase does)")
    with engine().begin() as conn:
        secure_public_schema(conn)
        conn.exec_driver_sql("create table public.made_later (id int primary key)")
        secure_public_schema(conn)  # a second run is harmless and covers the new table
        open_tables = (
            conn.exec_driver_sql(
                "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                "where n.nspname = 'public' and c.relkind = 'r' and not c.relrowsecurity"
            )
            .scalars()
            .all()
        )
        grants = conn.exec_driver_sql(
            "select table_name, grantee from information_schema.role_table_grants "
            "where table_schema = 'public' and grantee = any(%(r)s)",
            {"r": list(API_ROLES)},
        ).all()
    assert open_tables == []
    assert grants == []

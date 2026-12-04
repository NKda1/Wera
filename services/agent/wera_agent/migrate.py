"""Run Alembic migrations from code (startup, `wera migrate`, tests)."""

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection

from .paths import AGENT_DIR
from .settings import get_settings


def _config(url: str | None = None) -> Config:
    cfg = Config(str(AGENT_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(AGENT_DIR / "migrations"))
    cfg.attributes["url"] = url or get_settings().db_url
    return cfg


# Every schema the migrations create (0011 adds the last two). A Postgres database wiped for a
# fresh start — a test's, the eval's scratch — must lose all of them, or the next upgrade finds
# 0011's tables still there and fails.
SCHEMAS = ("public", "telemetry", "analytics")


def wipe_postgres(conn: Connection) -> None:
    """Empty a Postgres database back to a bare `public`, as a new SQLite file would be."""
    conn.exec_driver_sql(f"DROP SCHEMA IF EXISTS {', '.join(SCHEMAS)} CASCADE")
    conn.exec_driver_sql("CREATE SCHEMA public")


def empty_analytics(conn: Connection) -> None:
    """Drop everything in `analytics`, keeping the schema — and with it `wera_readonly`'s grants.

    For `wera reset`: the views there depend on the app's tables, so those can't be dropped while
    the views stand, and everything in it is derived from the data being deleted. Migration 0011
    makes it all again (and 0014 its OpenRouter views).
    """
    rows = conn.exec_driver_sql(
        "select table_name, table_type from information_schema.tables where table_schema = 'analytics'"
    ).all()
    for name, kind in rows:
        conn.exec_driver_sql(f'drop {"view" if kind == "VIEW" else "table"} if exists analytics."{name}" cascade')
    conn.exec_driver_sql("drop function if exists analytics.ts(text)")
    conn.exec_driver_sql("drop function if exists analytics.num(text)")
    # 3 Dec: and the views beside the app's tables (0022's `provider_spend_daily` reads `llm_calls`),
    # which stood in the way of `drop_all` in the same way. The migrations make them again.
    for (name,) in conn.exec_driver_sql("select table_name from information_schema.views where table_schema = 'public'").all():
        conn.exec_driver_sql(f'drop view if exists public."{name}" cascade')


def upgrade(url: str | None = None) -> None:
    command.upgrade(_config(url), "head")


# Supabase's API roles. PostgREST serves every table in `public` to them, with the publishable key
# that ships in the web app's bundle.
API_ROLES = ("anon", "authenticated")


def secure_public_schema(conn: Connection) -> list[str]:
    """Close every table in `public` to Supabase's API roles (1 Dec). Returns the tables it touched.

    The agent is the only reader of these tables and connects as the owner, which RLS doesn't stop;
    the web app's Supabase client only signs people in. So the right posture is RLS on with no
    policy, and no grants at all to `anon` or `authenticated`. Migrations don't know about Supabase,
    and LangGraph makes its checkpoint tables itself, so this runs after both, on every start: it
    is idempotent, and a table added later is covered the first time the agent starts.

    Postgres only, and only where the API roles exist. A local Postgres or SQLite has nobody to
    close the tables to.
    """
    if conn.dialect.name != "postgresql":
        return []
    present = (
        conn.exec_driver_sql("select rolname from pg_roles where rolname = any(%(r)s)", {"r": list(API_ROLES)}).scalars().all()
    )
    if set(present) != set(API_ROLES):
        return []
    roles = ", ".join(API_ROLES)
    tables = (
        conn.exec_driver_sql(
            "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = 'public' and c.relkind in ('r', 'p') and not c.relrowsecurity"
        )
        .scalars()
        .all()
    )
    for name in tables:
        conn.exec_driver_sql(f'alter table public."{name}" enable row level security')
    conn.exec_driver_sql(f"revoke all on all tables in schema public from {roles}")
    conn.exec_driver_sql(f"revoke all on all sequences in schema public from {roles}")
    # Supabase's own default grants hand every new table to the API roles; take that back too.
    conn.exec_driver_sql(f"alter default privileges in schema public revoke all on tables from {roles}")
    conn.exec_driver_sql(f"alter default privileges in schema public revoke all on sequences from {roles}")
    return list(tables)


def head() -> str | None:
    """The newest migration the code knows, as Alembic names it."""
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(_config()).get_current_head()

"""20 Dec (Phase 2, Task 8): what Supabase's advisors flagged — two foreign keys without a covering index,
and two analytics functions whose `search_path` a caller could change (migration 0037)."""

import pytest
from sqlalchemy import inspect, text

from wera_agent.db.session import engine


def index_columns(table: str) -> list[list[str]]:
    return [ix["column_names"] for ix in inspect(engine()).get_indexes(table)]


def test_applications_job_foreign_key_has_an_index(client):  # noqa: ARG001 — the database
    assert ["user_id", "job_id"] in index_columns("applications")


def test_account_watches_board_foreign_key_has_an_index(client):  # noqa: ARG001 — the database
    assert ["vendor", "token"] in index_columns("account_watches")


def test_the_analytics_functions_pin_their_search_path(client):  # noqa: ARG001 — the database
    if engine().dialect.name != "postgresql":
        pytest.skip("the analytics schema is Postgres only")
    with engine().connect() as conn:
        configs = dict(
            conn.execute(
                text(
                    "select p.proname, p.proconfig from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                    "where n.nspname = 'analytics' and p.proname in ('ts', 'num')"
                )
            ).all()
        )
    assert all(any(c.startswith("search_path=") for c in (cfg or [])) for cfg in configs.values()), configs

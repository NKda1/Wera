"""21 Dec: ready for Supabase's transaction pooler (port 6543), which takes far more clients than the
session pooler's 15 but doesn't support prepared statements. psycopg prepares a statement after its
fifth run, and LangGraph's Postgres checkpointer prepares every one (`prepare_threshold=0`); on the
transaction pooler both are switched off. The session pooler and a direct connection keep them."""

from __future__ import annotations

import pytest

from wera_agent.db.session import psycopg_connect_args
from wera_agent.graphs.checkpointer import checkpoint_connect_kwargs

SESSION = "postgresql://u:p@aws-1-eu-west-1.pooler.supabase.com:5432/postgres"
TRANSACTION = "postgresql://u:p@aws-1-eu-west-1.pooler.supabase.com:6543/postgres"


class TestTheAppsEngine:
    def test_no_prepared_statements_on_the_transaction_pooler(self):
        assert psycopg_connect_args(TRANSACTION)["prepare_threshold"] is None

    def test_the_session_pooler_keeps_them(self):
        assert "prepare_threshold" not in psycopg_connect_args(SESSION)

    def test_a_setting_says_so_for_a_pooler_on_another_port(self, monkeypatch):
        from wera_agent.settings import get_settings

        monkeypatch.setenv("DB_TRANSACTION_POOLER", "true")
        get_settings.cache_clear()
        assert psycopg_connect_args(SESSION)["prepare_threshold"] is None

    def test_the_engine_is_built_with_them(self, monkeypatch):
        from wera_agent.db import session

        built = {}
        real = session.create_engine

        def spy(url, **kwargs):
            built.update(kwargs)
            return real(url, **kwargs)

        monkeypatch.setattr(session, "create_engine", spy)
        session.make_engine(TRANSACTION)
        assert built["connect_args"]["prepare_threshold"] is None


class TestPackDraftsCheckpointer:
    def test_no_prepared_statements_on_the_transaction_pooler(self):
        kwargs = checkpoint_connect_kwargs(TRANSACTION)
        assert kwargs["prepare_threshold"] is None and kwargs["autocommit"] is True

    def test_elsewhere_it_connects_as_langgraph_does(self):
        assert checkpoint_connect_kwargs(SESSION)["prepare_threshold"] == 0

    @pytest.mark.parametrize("url", [SESSION, TRANSACTION])
    def test_rows_come_back_as_dicts(self, url):
        from psycopg.rows import dict_row

        assert checkpoint_connect_kwargs(url)["row_factory"] is dict_row

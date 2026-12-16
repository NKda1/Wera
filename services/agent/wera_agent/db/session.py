"""Engine and sessions. SQLite by default; Postgres when DATABASE_URL points at it."""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import ORMExecuteState, Session, sessionmaker, with_loader_criteria

from ..settings import get_settings
from ..tenancy import current_user
from .models import (
    AccountWatchRow,
    ApplicationRow,
    ContactRow,
    DecisionRow,
    DocumentRow,
    FitReportRow,
    IntakeRunRow,
    JobPreferencesRow,
    JobRow,
    JobSignalRow,
    LlmCallRow,
    MasterCvRow,
    MasterLetterRow,
    ProfileRow,
    SettingsRow,
    SkillNoteRow,
)


def make_engine(url: str) -> Engine:
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite":
        if parsed.database and parsed.database != ":memory:":
            from pathlib import Path

            Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 15})

        @event.listens_for(engine, "connect")
        def _pragmas(dbapi_conn, _record):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=15000")
            cur.close()

        return engine
    if parsed.drivername == "postgresql":
        url = parsed.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
    settings = get_settings()
    # A database that can't be reached fails in 10 s rather than hanging start-up (1 Dec: a VPN
    # swallowed the Supabase handshake and `pnpm dev` sat there with no error).
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        connect_args={"connect_timeout": 10},
    )


# Every table whose rows belong to one account. Each of them has a `user_id`, and the listener
# below keeps every ORM read, update and delete to the account in context. A new query is scoped
# without anyone remembering to scope it. `kv` is left out: it holds the platform's id counter as
# well, and `db/state.py` keys it explicitly.
ACCOUNT_OWNED = (
    MasterCvRow,
    ContactRow,
    ProfileRow,
    SettingsRow,
    JobRow,
    FitReportRow,
    ApplicationRow,
    DocumentRow,
    DecisionRow,
    IntakeRunRow,
    LlmCallRow,
    SkillNoteRow,
    AccountWatchRow,
    JobPreferencesRow,
    # 3 Dec (0024): near misses are one account's, read from its searches against its CV.
    JobSignalRow,
    # 6 Dec (0027): the master cover letter is the person's own writing.
    MasterLetterRow,
)


ACCOUNT_OWNED_TYPES = tuple(ACCOUNT_OWNED)


@event.listens_for(Session, "do_orm_execute")
def _to_the_account(state: ORMExecuteState) -> None:
    """Scope the statement to the account in context (see `tenancy`).

    A statement that must see every account (the scheduler listing them) opts out with
    `execution_options(all_accounts=True)`, and nothing else does.
    """
    if not (state.is_select or state.is_update or state.is_delete):
        return
    if state.execution_options.get("all_accounts"):
        return
    account = account_of(state.session)
    # Entity selects are scoped by the loader criteria below. A select of columns only
    # (`select(func.sum(LlmCallRow.cost_usd))`) names no entity, so its tables are filtered here.
    if state.is_select:
        owned_tables = {model.__table__: model for model in ACCOUNT_OWNED}
        for table in state.statement.get_final_froms():
            if table in owned_tables:
                state.statement = state.statement.where(table.c.user_id == account)
    # A plain expression, not a lambda: SQLAlchemy caches a lambda's SQL by its code, so the first
    # account's value would be reused for every later one. An expression carries the value as a bind.
    criteria: list[Any] = [with_loader_criteria(model, model.user_id == account, include_aliases=True) for model in ACCOUNT_OWNED]
    state.statement = state.statement.options(*criteria)


@lru_cache
def engine() -> Engine:
    return make_engine(get_settings().db_url)


@lru_cache
def telemetry_engine() -> Engine:
    return make_engine(get_settings().telemetry_db_url)


@lru_cache
def _factory() -> sessionmaker[Session]:
    return sessionmaker(engine(), expire_on_commit=False)


def owned(session: Session, model: type, *key: Any) -> Any:
    """The row of an account-owned model, for the account in context.

    `key` is the model's own key, and the account comes first: `owned(s, JobRow, job_id)`. A
    singleton (`contact`, `search_profile`, `settings`) has one row per account and no key:
    `owned(s, SettingsRow)`.
    """
    account = account_of(session)
    return session.get(model, (account, *key) if key else account)


@contextmanager
def transaction(account: str | None = None) -> Iterator[Session]:
    """One unit of work: commits on success, rolls back on any error.

    The session belongs to `account` (default: the account in context), and that is fixed for the
    whole unit of work, so a request's session keeps its account even where the context is not carried
    along.
    """
    with _factory().begin() as session:
        session.info["account"] = account or current_user()
        yield session


def account_of(session: Session) -> str:
    """The account a session works for: the one it was opened for, or the one in context."""
    return session.info.get("account") or current_user()


@event.listens_for(Session, "before_flush")
def _stamp_new_rows(session: Session, _context: Any, _instances: Any) -> None:
    """A new account-owned row belongs to the session's account, whatever the context says."""
    account = account_of(session)
    for obj in session.new:
        if isinstance(obj, ACCOUNT_OWNED_TYPES) and getattr(obj, "user_id", None) is None:
            obj.user_id = account


def reset_caches() -> None:
    """Tests and `wera reset`: forget the engine so a new DATABASE_URL takes effect."""
    if engine.cache_info().currsize:
        engine().dispose()
    engine.cache_clear()
    telemetry_engine.cache_clear()
    _factory.cache_clear()
    # 15 Dec (M45): the kill switches read through a short cache, from the database just forgotten.
    from ..services import kill

    kill.forget()

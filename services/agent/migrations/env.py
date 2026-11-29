"""Alembic environment. The database URL comes from WERA's settings, never from alembic.ini."""

from alembic import context

from wera_agent.db.models import Base
from wera_agent.db.session import make_engine
from wera_agent.settings import get_settings

config = context.config
target_metadata = Base.metadata


def _url() -> str:
    return config.attributes.get("url") or get_settings().db_url


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


def _run_on(conn) -> None:  # noqa: ANN001 — an Alembic connection
    # SQLite ignores `PRAGMA foreign_keys` inside a transaction, so it is switched off before the
    # migrations open one, and back on after. Migration 0020 rebuilds tables that other tables
    # reference, and a DROP with enforcement on would cascade into them (see that file).
    sqlite = conn.dialect.name == "sqlite"
    if sqlite:
        # Committed straight away: the pragma must not leave a transaction open, or Alembic's own
        # transaction would see one already open and never commit its migrations.
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        conn.commit()
    context.configure(connection=conn, target_metadata=target_metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()
    if sqlite:
        conn.commit()
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        conn.commit()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        _run_on(connection)
        return
    engine = make_engine(_url())
    with engine.connect() as conn:
        _run_on(conn)
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

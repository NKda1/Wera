"""jobs brief: each job's JSON without its description, kept by Postgres, for reads that skip it (7 Dec)

A "where" change re-reads every hidden job (`Store.refilter_hidden`). M27 read them as
`data - 'descriptionMd' - 'descriptionView'`, which sends 3.7 MB rather than ~50 MB — but Postgres
still unpacks each row's whole stored JSON to take the keys off, and that was 3.4–6.6 s of server
time for 3,551 rows (EXPLAIN ANALYZE, all buffer hits). Reading plain columns of the same rows took
3 ms. So the light copy is stored: a generated column, written by Postgres on every insert and
update of `data`, so no write path has to remember it.

Postgres only, and not in the models: SQLite reads the same thing with `json_remove`
(`Store._jobs_without_description`), and a column the models don't know is left alone by every
copy that goes through them (`db.import_sqlite`, the eval databases). Adding a stored generated
column rewrites `jobs` once, under its lock — seconds at today's size.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-07 22:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0028"
down_revision: str | Sequence[str] | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("ALTER TABLE jobs ADD COLUMN brief jsonb GENERATED ALWAYS AS (data - 'descriptionMd' - 'descriptionView') STORED")


def downgrade() -> None:
    """Downgrade schema."""
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("ALTER TABLE jobs DROP COLUMN brief")

"""companies: one shared watchlist of employer boards, and each account's watch on it (ATS-05)

The watchlist used to be one file, `config/companies.yaml`, written by any account's discovery run.
Every account's first run searched again, and the file kept only the boards its own pass found, so
accounts overwrote each other's boards. Now:

* `companies` is global, like `crawl_cache`: one row per board (vendor, token), with its industry
  tag, its role families and countries, and its health (when it was last read, what it said, how
  many failed fetches in a row). A board's feed is the same for everyone, so it is fetched once.
* `account_watches` is per account: which shared boards this account watches, and whether it
  pinned them. Adding a watch touches only that account's rows.
* `atsDiscoveredAt`, the discovery clock, moves to the platform's owner, so one pass serves every
  account. The local account's value is copied across, so an install doesn't search again at once.

Nothing is copied out of `companies.yaml` here. Its hand-pinned entries are imported by the app
on the next watchlist run, and the restore of earlier finds is a separate, reviewed step.

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-30 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0021"
down_revision: str | Sequence[str] | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LOCAL = "local"
PLATFORM = "_platform"
JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "companies",
        sa.Column("vendor", sa.String(16), primary_key=True),
        sa.Column("token", sa.String(128), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("industry_code", sa.String(1)),
        sa.Column("industry_label", sa.String(120)),
        sa.Column("role_families", JSON, nullable=False),
        sa.Column("countries", JSON, nullable=False),
        sa.Column("matched_title", sa.Text()),
        sa.Column("discovered_on", sa.Date()),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("terms_reviewed_on", sa.Date()),
        sa.Column("last_checked_at", sa.String(32)),
        sa.Column("last_status", sa.String(32)),
        sa.Column("last_job_count", sa.Integer()),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_companies_industry_code", "companies", ["industry_code"])

    op.create_table(
        "account_watches",
        sa.Column("user_id", sa.String(64), primary_key=True),
        sa.Column("vendor", sa.String(16), primary_key=True),
        sa.Column("token", sa.String(128), primary_key=True),
        sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("added_on", sa.Date(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["vendor", "token"], ["companies.vendor", "companies.token"], ondelete="CASCADE"),
    )

    # The discovery clock is the platform's now, so the local account's value is what one pass
    # would have left. A fresh install has none, and its first run searches as before.
    # Not copied twice: a downgrade leaves the platform's row behind, and a second upgrade must not
    # collide with it.
    op.execute(
        f"insert into kv (user_id, key, value) select '{PLATFORM}', key, value from kv "
        f"where user_id = '{LOCAL}' and key = 'atsDiscoveredAt' "
        f"and not exists (select 1 from kv where user_id = '{PLATFORM}' and key = 'atsDiscoveredAt')"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("account_watches")
    op.drop_index("ix_companies_industry_code", table_name="companies")
    op.drop_table("companies")

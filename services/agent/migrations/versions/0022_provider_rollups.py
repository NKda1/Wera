"""provider rollups: what each provider was asked and refused per day, and a run's refusals (Phase 6)

`provider_calls_daily` holds, per UTC day, provider and account (null for the day's total), the calls
the guard made and the calls it turned away. An account's row is written as its calls happen; the
null-account row is the midnight snapshot of the Redis meters (`services.provider_rollups`).

`provider_spend_daily` is the analytics view: each rollup row beside the model spend (`llm_calls`) for
the same day and account, so "Serper was refused 40 times and the model cost $3.10 that day" is one
query. The spend is a correlated subquery rather than a join, so a null-account row is not multiplied
by every account that spent that day.

`intake_runs.refusals` holds what a run was refused, in words, for its row in the run summary.

Revision ID: 0022
Revises: 0020
Create Date: 2026-11-31 09:00:00.000000

Note: written on a worktree where 0021 (the companies database) does not exist yet. If 0021 lands
first, its down_revision must be "0020" and this one's must become "0021".
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0022"
down_revision: str | Sequence[str] | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEW = """
CREATE VIEW provider_spend_daily AS
SELECT
    p.day AS day,
    p.provider AS provider,
    p.account AS account,
    p.calls AS calls,
    p.refusals AS refusals,
    (
        SELECT COUNT(*) FROM llm_calls l
        WHERE substr(l.called_at, 1, 10) = p.day
          AND (p.account IS NULL OR l.user_id = p.account)
    ) AS llm_calls,
    (
        SELECT COALESCE(SUM(l.cost_usd), 0) FROM llm_calls l
        WHERE substr(l.called_at, 1, 10) = p.day
          AND (p.account IS NULL OR l.user_id = p.account)
    ) AS llm_cost_usd
FROM provider_calls_daily p
"""


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "provider_calls_daily",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("day", sa.String(length=10), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("account", sa.String(length=64), nullable=True),
        sa.Column("calls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("refusals", sa.Integer(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_provider_calls_daily_day", "provider_calls_daily", ["day"])
    op.create_index("ix_provider_calls_daily_provider", "provider_calls_daily", ["provider"])
    op.create_index("ix_provider_calls_daily_account", "provider_calls_daily", ["account"])
    with op.batch_alter_table("intake_runs", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "refusals",
                sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
                nullable=False,
                server_default="[]",
            )
        )
    op.execute(VIEW)


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP VIEW IF EXISTS provider_spend_daily")
    with op.batch_alter_table("intake_runs", schema=None) as batch_op:
        batch_op.drop_column("refusals")
    op.drop_index("ix_provider_calls_daily_account", table_name="provider_calls_daily")
    op.drop_index("ix_provider_calls_daily_provider", table_name="provider_calls_daily")
    op.drop_index("ix_provider_calls_daily_day", table_name="provider_calls_daily")
    op.drop_table("provider_calls_daily")

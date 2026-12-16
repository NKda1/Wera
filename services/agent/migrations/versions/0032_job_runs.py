"""job runs: what each scheduled job did, and when (15 Dec, M44)

`job_runs`, global like `companies`: one row per scheduled job run, written by the one wrapper every
job in `wera scheduler` goes through (`services.job_runs`), and one per account for the per-account
passes (the daily intake, each scheduled search). `status` is ok, failed, skipped or missed; `error` is
the exception's text, cut short; `detail` is what the run counted (accounts skipped, untagged mail).
The watchdog reads the last ok run of each job against its trigger to see a missed slot, and start-up
reads it for the backup, rollup and harvest catch-ups.

Adds a table and changes no existing row.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-15 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0032"
down_revision: str | Sequence[str] | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "job_runs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("job", sa.String(120), nullable=False),
        sa.Column("account", sa.String(64)),
        sa.Column("started_at", sa.String(32), nullable=False),
        sa.Column("finished_at", sa.String(32)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error", sa.Text()),
        sa.Column("detail", JSON, nullable=False),
    )
    op.create_index("ix_job_runs_job_started", "job_runs", ["job", "started_at"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_job_runs_job_started", table_name="job_runs")
    op.drop_table("job_runs")

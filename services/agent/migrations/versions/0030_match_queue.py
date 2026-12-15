"""match queue: the watchlist matched against the corpus, and each job's posting (9 Dec, M34)

The watchlist stops fetching boards per account: the matcher reads the shared postings (0029) past
each account's watermark and stores only what it keeps, and the near misses. Two things make room:

* `jobs.posting_id`, nullable and indexed: the corpus posting a job was matched from. No foreign key —
  closed postings are pruned after `crawler.retain_closed_days`, and the account's job outlives them.
  Null for every job saved before this, and for a job no posting stands behind (a board search's, an
  alert's, an organisation's post).
* `match_queue`, global like `companies`: one row per account the matcher works for, claimed by
  `wera worker` with `FOR UPDATE SKIP LOCKED` and held by a lease. It also keeps the account's
  watermark in the corpus, `(watermark_at, watermark_id)`, moved on only after a pass's jobs are saved.

Adds a column and a table and changes no existing row; with `matcher.mode` at `legacy` (the default)
nothing reads or writes either.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-09 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0030"
down_revision: str | Sequence[str] | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("posting_id", sa.Integer()))
    op.create_index("ix_jobs_posting_id", "jobs", ["posting_id"])

    op.create_table(
        "match_queue",
        sa.Column("account", sa.String(64), primary_key=True),
        sa.Column("due_at", sa.String(32), nullable=False),
        sa.Column("lease_until", sa.String(32)),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(300)),
        sa.Column("scheduled", sa.Boolean(), nullable=False),
        sa.Column("watermark_at", sa.String(32)),
        sa.Column("watermark_id", sa.Integer()),
        sa.Column("matched_at", sa.String(32)),
    )
    op.create_index("ix_match_queue_due_at", "match_queue", ["due_at"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_match_queue_due_at", table_name="match_queue")
    op.drop_table("match_queue")
    op.drop_index("ix_jobs_posting_id", table_name="jobs")
    with op.batch_alter_table("jobs", schema=None) as batch_op:
        batch_op.drop_column("posting_id")

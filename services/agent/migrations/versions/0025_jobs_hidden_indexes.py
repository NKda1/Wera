"""jobs hidden indexes: the Jobs screen's hidden-job reads from an index, not from every row (4 Dec)

`GET /jobs/meta` took 4.5 s on every Jobs screen load. Its near-miss sample asked for the newest
hidden jobs whose `hiddenReason` is a near miss, and with no index Postgres read every hidden job's
JSON to find them — about 3,400 rows for a handful of matches, 3.4 s of it.

* `ix_jobs_hidden_near`: a partial index of the near misses alone, newest first per account. Its
  predicate is `models.NEAR_MISS_SQL` exactly, the same text the store's query writes out
  (`Store._near_miss_clause`), so the planner can prove the query implies it.
* `ix_jobs_user_status_seen`: one account's jobs of one status by `first_seen`, for the rest of the
  hidden sample (newest first, stopping at the limit) and the other per-status lists.

Indexes only: nothing is read or rewritten. SQLite gets the same two (it supports partial indexes).

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-04 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0025"
down_revision: str | Sequence[str] | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# `models.NEAR_MISS_SQL` as it was when this ran; a migration doesn't follow later edits to a model.
NEAR_MISS_SQL = "coalesce(data ->> 'hiddenReason', '') LIKE '%Close to your titles, but not one of them%'"
PREDICATE = f"status = 'hidden' AND {NEAR_MISS_SQL}"


def upgrade() -> None:
    op.create_index("ix_jobs_user_status_seen", "jobs", ["user_id", "status", "first_seen"])
    op.create_index(
        "ix_jobs_hidden_near",
        "jobs",
        ["user_id", "first_seen"],
        postgresql_where=sa.text(PREDICATE),
        sqlite_where=sa.text(PREDICATE),
    )


def downgrade() -> None:
    op.drop_index("ix_jobs_hidden_near", table_name="jobs")
    op.drop_index("ix_jobs_user_status_seen", table_name="jobs")

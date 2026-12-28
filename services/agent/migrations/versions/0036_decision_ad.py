"""decisions keep their ad (20 Dec, Phase 2)

* `decisions.posting_id`: the corpus posting the decided job came from, when it came from one.
* `decisions.ad`: the ad the decision was made on, cut to `job_description_limit` (6,000) characters as
  `fit.score` reads it.

Per-account evals (Phase 4) score a person's past decisions again, and the job row doesn't outlive a CV
import. Backfilled for decisions whose job row still exists.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-20 14:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0036"
down_revision: str | Sequence[str] | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# `wera().job_description_limit`, written out: a migration must not change with the config.
AD_LIMIT = 6000


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("decisions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("posting_id", sa.Integer()))
        batch_op.add_column(sa.Column("ad", sa.Text()))
    # The backfill: from the decided job's row, by the same account, where it still exists.
    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            f"""
            update decisions d
               set ad = nullif(left(j.data->>'descriptionMd', {AD_LIMIT}), ''),
                   posting_id = j.posting_id
              from jobs j
             where j.id = d.job_id and j.user_id = d.user_id
            """
        )
    else:
        op.execute(
            f"""
            update decisions
               set ad = (select nullif(substr(json_extract(j.data, '$.descriptionMd'), 1, {AD_LIMIT}), '')
                           from jobs j where j.id = decisions.job_id and j.user_id = decisions.user_id),
                   posting_id = (select j.posting_id from jobs j
                                  where j.id = decisions.job_id and j.user_id = decisions.user_id)
            """
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("decisions", schema=None) as batch_op:
        batch_op.drop_column("ad")
        batch_op.drop_column("posting_id")

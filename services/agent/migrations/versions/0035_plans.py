"""plans: what each account may use (15 Dec, M47)

* `users.plan`: "beta", "standard" or "pro" (`plans:` in config/wera.yaml, `services/plans.py`). Every
  existing account is backfilled to "beta": the beta is free and every account is on it. Stripe will set
  it next (`plans.set_plan`, one function for the admin page and the webhook).
* `users.plan_changed_at`: when it last changed; null for an account that was never moved off its first.

Adds two columns and changes no row except the backfill. Erased with the account (`users` is).

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-15 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0035"
# 15 Dec (M47): after M46's 0034, which is built alongside this one.
down_revision: str | Sequence[str] | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("users", schema=None) as batch_op:
        # `server_default` so the column can be added NOT NULL to a table that has rows (see 0006).
        batch_op.add_column(sa.Column("plan", sa.String(32), nullable=False, server_default="beta"))
        batch_op.add_column(sa.Column("plan_changed_at", sa.String(32)))
    op.execute("update users set plan = 'beta' where plan is null or plan = ''")


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("plan_changed_at")
        batch_op.drop_column("plan")

"""roles and the admin audit (15 Dec, M42)

* `users.role`, "user" or "admin", backfilled from `is_admin`. `is_admin` stays, kept in step, so an
  older reader still answers; `role` is what the agent reads now. Granted *and revoked* from
  `ADMIN_EMAILS` on start and on each sign-in (`accounts.sync_admin_roles`).
* `users.email_verified`: whether the sign-in said the address is confirmed. An address grants admin
  only when it is; a row from before this has false until its next sign-in says otherwise.
* `admin_audit`, global like `companies`: one row per admin action (clearing jobs, a role granted or
  revoked, an account's budget changed).

Adds two columns and a table; changes no row except the backfill.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-15 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0031"
down_revision: str | Sequence[str] | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("users", schema=None) as batch_op:
        # `server_default` so the columns can be added NOT NULL to a table that has rows (see 0006).
        batch_op.add_column(sa.Column("role", sa.String(16), nullable=False, server_default="user"))
        batch_op.add_column(sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute("update users set role = 'admin' where is_admin")

    op.create_table(
        "admin_audit",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("at", sa.String(32), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("target", sa.String(320)),
        sa.Column("detail", JSON, nullable=False),
    )
    op.create_index("ix_admin_audit_at", "admin_audit", ["at"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_admin_audit_at", table_name="admin_audit")
    op.drop_table("admin_audit")
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("email_verified")
        batch_op.drop_column("role")

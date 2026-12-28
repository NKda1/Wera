"""search_path pinned on the analytics functions, and two foreign keys indexed (20 Dec, Phase 2)

Supabase's advisors (20 Dec):
* `analytics.ts(text)` and `analytics.num(text)` had a role-mutable `search_path` (0011, 0014): pinned to
  `pg_catalog`, which is all their bodies use (a regex match and a cast). Postgres only.
* `applications (user_id, job_id)` → `jobs` and `account_watches (vendor, token)` → `companies` had no
  covering index: a delete or update on the parent scanned the child.

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-20 17:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0037"
down_revision: str | Sequence[str] | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTIONS = ("analytics.ts(text)", "analytics.num(text)")


def _functions_exist() -> bool:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return False
    return bool(bind.exec_driver_sql("select to_regprocedure('analytics.ts(text)') is not null").scalar())


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index("ix_applications_user_job", "applications", ["user_id", "job_id"], if_not_exists=True)
    op.create_index("ix_account_watches_vendor_token", "account_watches", ["vendor", "token"], if_not_exists=True)
    if _functions_exist():
        for fn in FUNCTIONS:
            op.execute(f"alter function {fn} set search_path = pg_catalog")


def downgrade() -> None:
    """Downgrade schema."""
    if _functions_exist():
        for fn in FUNCTIONS:
            op.execute(f"alter function {fn} reset search_path")
    op.drop_index("ix_account_watches_vendor_token", table_name="account_watches", if_exists=True)
    op.drop_index("ix_applications_user_job", table_name="applications", if_exists=True)

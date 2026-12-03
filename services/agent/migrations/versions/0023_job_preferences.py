"""job preferences: each account's answers to the Job Type QA (PRF-07)

The first step of onboarding asks what kind of job the person wants: a role family, employment
types, level, work mode, a salary floor, industries, deal-breakers, countries and whether they would
relocate. Every answer is optional. One row per account, holding `JobPreferences` as JSON; no row
means the QA was skipped or never seen. Row-level security comes from `migrate.secure_public_schema`
on the next start, as for every table.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-01 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0023"
down_revision: str | Sequence[str] | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "job_preferences",
        sa.Column("user_id", sa.String(64), primary_key=True),
        sa.Column("data", JSON, nullable=False),
        sa.Column("updated_at", sa.String(32), nullable=False),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("job_preferences")

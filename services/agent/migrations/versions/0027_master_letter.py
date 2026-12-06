"""master letter: each account's own cover letter, which every pack's letter is adapted from (6 Dec)

Optional and recommended. The person uploads or pastes a letter they wrote; WERA keeps its body
paragraphs (date, addresses, greeting, sign-off and contact lines are taken off in code first),
each with an id `ml-01`… so a pack's letter can cite it as it cites CV lines. One row per account,
holding `MasterLetter` as JSON; no row means letters are written from the CV alone, as before.
Row-level security comes from `migrate.secure_public_schema` on the next start, as for every table.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-06 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0027"
down_revision: str | Sequence[str] | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "master_letter",
        sa.Column("user_id", sa.String(64), primary_key=True),
        sa.Column("data", JSON, nullable=False),
        sa.Column("saved_at", sa.String(32), nullable=False),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("master_letter")

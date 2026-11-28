"""application interview date

The next interview on an application, set on the tracker (TRK-04, 23 Nov).

The tracker showed an application's submitted and follow-up dates, but an interview lived only in
the notes ("Technical screen Thursday 22 October, 14:00"), so nothing could say it was coming.
One nullable column; the board's "Due this week" strip reads it beside the follow-up date.

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-23 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0019"
down_revision: str | Sequence[str] | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("applications", schema=None) as batch_op:
        batch_op.add_column(sa.Column("interview_at", sa.String(length=32), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("applications", schema=None) as batch_op:
        batch_op.drop_column("interview_at")

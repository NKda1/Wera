"""feedback: what people send with the Feedback button (15 Dec, M46)

`feedback`, global like `job_runs`: one row per message from the app's Feedback button (`POST /feedback`),
read by `/admin` (`GET /admin/feedback`). `account` names the writer, so `services.erase` deletes and
exports an account's rows with the other `account`-column tables. `page` is the path the button was
pressed on; `rating` is 1-5 or null; `message` is at most 2000 characters (checked by the API).

Adds a table and changes no existing row.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-15 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0034"
down_revision: str | Sequence[str] | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "feedback",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("at", sa.String(32), nullable=False),
        sa.Column("account", sa.String(64), nullable=False),
        sa.Column("page", sa.String(200)),
        sa.Column("rating", sa.Integer()),
        sa.Column("message", sa.Text(), nullable=False),
    )
    op.create_index("ix_feedback_at", "feedback", ["at"])
    op.create_index("ix_feedback_account", "feedback", ["account"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_feedback_account", table_name="feedback")
    op.drop_index("ix_feedback_at", table_name="feedback")
    op.drop_table("feedback")

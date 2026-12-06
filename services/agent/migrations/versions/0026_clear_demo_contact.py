"""clear demo contact: accounts no longer carry the demo's contact details (6 Dec)

Accounts made before `accounts._provision` gave new accounts an empty contact row were seeded with
the local demo's: Jordan Ellery's email and phone, and through the export, his "London". A real
person's CV went out headed with a stranger's email address, and the London beside a Geneva CV.

Only rows that still hold exactly the demo's email are cleared, and never the local account's (the
demo is its contact on purpose). `email` is NOT NULL, so it becomes '' — what `_provision` writes
for a new account and what the editor shows as "not given"; phone and address become NULL. A row
the person has changed in any way is left as it is.

Data only, and not undone: the downgrade cannot know which rows held the demo, and putting a
stranger's contact details back is not a state worth restoring.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-06 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0026"
down_revision: str | Sequence[str] | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# `services.seed`'s demo contact as it was when this ran.
DEMO_EMAIL = "jordan.ellery@example.com"
DEMO_PHONE = "+44 7700 900123"


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE contact SET email = '', phone = NULL, address = NULL "
            "WHERE user_id <> 'local' AND email = :email AND (phone IS NULL OR phone = :phone)"
        ).bindparams(email=DEMO_EMAIL, phone=DEMO_PHONE)
    )


def downgrade() -> None:
    pass

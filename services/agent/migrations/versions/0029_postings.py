"""postings: one shared corpus of every board's open postings, and the crawler's schedule on `companies` (8 Dec, M32)

Every account's watchlist run used to fetch, parse, collapse, filter and store every posting of
every board it watches — about 3,500 rows an account, most of them hidden — so the same Greenhouse
board was read and kept once per account that watched it. The corpus keeps each posting once:

* `postings` is global, like `companies`: one row per posting (`key` is `dedupe.key_for`, the
  posting's ATS identity), written only when it is new, when its content changes (`content_hash`)
  or when it closes (`closed_at`; open is null). Never once per refresh: when a board was last read
  lives on the board (`companies.last_checked_at`). `data` is the normalised `Job` without its
  description, which is the `description` column, so the text is stored once. `title_vec` and
  `text_vec` are float16 embeddings (384 dimensions, 768 bytes), the same bytes on both dialects,
  filled by the crawler's embed pass.
* `companies` gains the crawler's schedule: `next_due_at` (null: due now), `lease_until` (the
  worker fetching it), `etag` and `last_modified` (stored only, for a later conditional GET),
  `body_hash` (an unchanged answer writes nothing), `change_rate` (how often a fetch finds it
  changed, an EWMA that sets the interval) and `last_changed_at`.

The open-postings index and the embed pass's queue (`ix_postings_unembedded`, the open postings
still without vectors) are partial on both dialects, as 0025's are. Shadow only: nothing reads the
corpus yet (M34 does), so this adds tables and columns and changes no existing row.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-08 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0029"
down_revision: str | Sequence[str] | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
# `models.OPEN_POSTING_SQL` and `models.UNEMBEDDED_SQL` as they were when this ran.
OPEN = "closed_at IS NULL"
UNEMBEDDED = "text_vec IS NULL AND closed_at IS NULL"


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "postings",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(512), nullable=False),
        sa.Column("source_kind", sa.String(8), nullable=False),
        sa.Column("vendor", sa.String(32), nullable=False),
        sa.Column("board_token", sa.String(128)),
        sa.Column("external_id", sa.String(256)),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("title_norm", sa.Text(), nullable=False),
        sa.Column("company", sa.Text(), nullable=False),
        sa.Column("country", sa.String(2)),
        sa.Column("city", sa.Text()),
        sa.Column("remote", sa.String(8)),
        sa.Column("posted_at", sa.String(32)),
        sa.Column("closes_at", sa.String(32)),
        sa.Column("first_seen", sa.String(32), nullable=False),
        sa.Column("changed_at", sa.String(32), nullable=False),
        sa.Column("closed_at", sa.String(32)),
        sa.Column("content_hash", sa.String(32), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("data", JSON, nullable=False),
        sa.Column("title_vec", sa.LargeBinary()),
        sa.Column("text_vec", sa.LargeBinary()),
        sa.Column("embed_model", sa.String(128)),
        sa.UniqueConstraint("key", name="uq_postings_key"),
    )
    op.create_index(
        "ix_postings_open_country",
        "postings",
        ["country", "changed_at"],
        postgresql_where=sa.text(OPEN),
        sqlite_where=sa.text(OPEN),
    )
    op.create_index("ix_postings_board", "postings", ["vendor", "board_token"])
    op.create_index("ix_postings_changed", "postings", ["changed_at", "id"])
    # The embed pass's queue: the open postings still without vectors, and nothing else.
    op.create_index(
        "ix_postings_unembedded",
        "postings",
        ["id"],
        postgresql_where=sa.text(UNEMBEDDED),
        sqlite_where=sa.text(UNEMBEDDED),
    )

    with op.batch_alter_table("companies", schema=None) as batch_op:
        batch_op.add_column(sa.Column("next_due_at", sa.String(32)))
        batch_op.add_column(sa.Column("lease_until", sa.String(32)))
        batch_op.add_column(sa.Column("etag", sa.String(256)))
        batch_op.add_column(sa.Column("last_modified", sa.String(64)))
        batch_op.add_column(sa.Column("body_hash", sa.String(32)))
        batch_op.add_column(sa.Column("change_rate", sa.Float()))
        batch_op.add_column(sa.Column("last_changed_at", sa.String(32)))
    op.create_index("ix_companies_next_due_at", "companies", ["next_due_at"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_companies_next_due_at", table_name="companies")
    with op.batch_alter_table("companies", schema=None) as batch_op:
        batch_op.drop_column("last_changed_at")
        batch_op.drop_column("change_rate")
        batch_op.drop_column("body_hash")
        batch_op.drop_column("last_modified")
        batch_op.drop_column("etag")
        batch_op.drop_column("lease_until")
        batch_op.drop_column("next_due_at")
    op.drop_index("ix_postings_unembedded", table_name="postings")
    op.drop_index("ix_postings_changed", table_name="postings")
    op.drop_index("ix_postings_board", table_name="postings")
    op.drop_index("ix_postings_open_country", table_name="postings")
    op.drop_table("postings")

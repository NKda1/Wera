"""job signals owner: a near miss belongs to the account whose search found it (3 Dec)

0020 gave every person-owned table a `user_id` and left `job_signals` (0017) out. It isn't a shared
cache: a near miss is chosen by one account's CV similarity, from that account's searches and
hidden jobs, and `job_id` names that account's job. Without an owner the session layer couldn't
scope it, so every account's Upskills, "Also search for" title suggestions and analyst vocabulary
read every other account's near misses, and a posting one account had read was never read for
another.

The rows that exist are given an owner, most certain first:

1. the account that owns the saved job the row was read from (`job_id`), when exactly one does;
2. else the account whose search was running when the row was read (`seen_at` within one of its
   `intake_runs`, started to finished), when exactly one account's was;
3. else the oldest account in `users` (`local` on a self-hosted install; on a database with no
   accounts at all, `local`).

Nothing is deleted. Steps 1–2 only consider accounts in `users`, so a stray row written as `local`
on a hosted database (the 2 Dec context bug) never claims a signal. Keyed (user_id, key) after, so
two accounts nearly matching one posting each keep their own row. Row-level security is already on
for the table (`migrate.secure_public_schema`), with no policy, as for every table.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-03 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0024"
down_revision: str | Sequence[str] | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
LOCAL = "local"

# 1. The saved job's owner, when exactly one account in `users` has a job with that id.
BY_JOB = """
update job_signals set user_id = (
    select min(j.user_id) from jobs j where j.id = job_signals.job_id and j.user_id in (select id from users)
)
where user_id is null and job_id is not null and (
    select count(distinct j.user_id) from jobs j where j.id = job_signals.job_id and j.user_id in (select id from users)
) = 1
"""
# 2. The account whose search was running when the row was read. ISO strings in one format compare
# as times; a run still going (no finish) covers only its start.
BY_RUN = """
update job_signals set user_id = (
    select min(r.user_id) from intake_runs r
    where r.user_id in (select id from users)
      and r.started_at <= job_signals.seen_at and job_signals.seen_at <= coalesce(r.finished_at, r.started_at)
)
where user_id is null and (
    select count(distinct r.user_id) from intake_runs r
    where r.user_id in (select id from users)
      and r.started_at <= job_signals.seen_at and job_signals.seen_at <= coalesce(r.finished_at, r.started_at)
) = 1
"""


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    with op.batch_alter_table("job_signals") as batch:
        batch.add_column(sa.Column("user_id", sa.String(64), nullable=True))
    op.execute(BY_JOB)
    op.execute(BY_RUN)
    # 3. The oldest account; `local` when there are none.
    oldest = bind.execute(sa.text("select id from users order by created_at, id limit 1")).scalar() or LOCAL
    op.execute(sa.text("update job_signals set user_id = :owner where user_id is null").bindparams(owner=oldest))

    if bind.dialect.name == "postgresql":
        op.execute("alter table job_signals alter column user_id set not null")
        op.execute("alter table job_signals drop constraint job_signals_pkey")
        op.execute("alter table job_signals add primary key (user_id, key)")
        return
    # SQLite can't change a primary key in place: the table is rebuilt under the new one, rows copied.
    columns = "user_id, key, url, job_id, title, company, source, similarity, keywords, education, job_hash, seen_at"
    op.create_table(
        "job_signals__owner",
        sa.Column("user_id", sa.String(64), primary_key=True),
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("job_id", sa.String(64), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("company", sa.Text(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("similarity", sa.Float(), nullable=True),
        sa.Column("keywords", JSON, nullable=False),
        sa.Column("education", JSON, nullable=True),
        sa.Column("job_hash", sa.String(32), nullable=True),
        sa.Column("seen_at", sa.String(32), nullable=False),
    )
    op.execute(f"insert into job_signals__owner ({columns}) select {columns} from job_signals")
    op.drop_index("ix_job_signals_seen_at", table_name="job_signals")
    op.drop_index("ix_job_signals_job_id", table_name="job_signals")
    op.drop_table("job_signals")
    op.rename_table("job_signals__owner", "job_signals")
    op.create_index("ix_job_signals_job_id", "job_signals", ["job_id"])
    op.create_index("ix_job_signals_seen_at", "job_signals", ["seen_at"])


def downgrade() -> None:
    """Downgrade schema: back to one row a posting. Where two accounts had read one posting, the
    most recently read row is kept (ties: the lower account id) and the others are dropped."""
    op.execute(
        """
        delete from job_signals where exists (
            select 1 from job_signals o
            where o.key = job_signals.key
              and (o.seen_at > job_signals.seen_at or (o.seen_at = job_signals.seen_at and o.user_id < job_signals.user_id))
        )
        """
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("alter table job_signals drop constraint job_signals_pkey")
        op.execute("alter table job_signals drop column user_id")
        op.execute("alter table job_signals add primary key (key)")
        return
    columns = "key, url, job_id, title, company, source, similarity, keywords, education, job_hash, seen_at"
    op.create_table(
        "job_signals__shared",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("job_id", sa.String(64), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("company", sa.Text(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("similarity", sa.Float(), nullable=True),
        sa.Column("keywords", JSON, nullable=False),
        sa.Column("education", JSON, nullable=True),
        sa.Column("job_hash", sa.String(32), nullable=True),
        sa.Column("seen_at", sa.String(32), nullable=False),
    )
    op.execute(f"insert into job_signals__shared ({columns}) select {columns} from job_signals")
    op.drop_index("ix_job_signals_seen_at", table_name="job_signals")
    op.drop_index("ix_job_signals_job_id", table_name="job_signals")
    op.drop_table("job_signals")
    op.rename_table("job_signals__shared", "job_signals")
    op.create_index("ix_job_signals_job_id", "job_signals", ["job_id"])
    op.create_index("ix_job_signals_seen_at", "job_signals", ["seen_at"])

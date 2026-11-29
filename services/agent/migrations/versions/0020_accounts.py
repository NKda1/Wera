"""accounts: every person-owned row belongs to one account (Phase 3 M2)

Self-hosted WERA has one account, `local`, and every existing row becomes its. Hosted WERA has
one per signed-in person, so:

* `users` holds the accounts; `local` is the admin of a self-hosted install.
* Every person-owned table gets a `user_id`, filled with `local` for the rows that exist.
* The singletons (`contact`, `search_profile`, `settings`) are one row per account.
* `master_cv` is keyed by account and version; `kv` and `skill_notes` by account too.
* A job is the account's own row: `jobs` is keyed by (user_id, id), unique on (user_id,
  dedupe_key), and its children reference it by both columns. Two accounts can find the same
  posting without sharing a row.

Postgres changes the keys in place. SQLite cannot, so the changed tables are rebuilt: the new
table is created, the rows are copied, the old one is dropped, and the new one takes its name.
SQLite checks foreign keys at every DROP, and a DROP of `jobs` would cascade into `fit_reports`,
so `env.py` turns foreign-key enforcement off for this run and this migration checks them after.

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-29 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0020"
down_revision: str | Sequence[str] | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LOCAL = "local"
EPOCH = "2026-11-29T00:00:00.000Z"
# The tables that gain a user_id, with the ones whose keys change alongside.
OWNED = (
    "master_cv",
    "contact",
    "search_profile",
    "settings",
    "jobs",
    "fit_reports",
    "applications",
    "documents",
    "decisions",
    "intake_runs",
    "llm_calls",
    "kv",
    "skill_notes",
)
JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _postgres() -> None:
    add = "varchar(64) not null default 'local'"
    for table in OWNED:
        op.execute(f"alter table {table} add column user_id {add}")
        op.execute(f"alter table {table} alter column user_id drop default")
    # The singletons: one row per account, so the old id goes.
    for table in ("contact", "search_profile", "settings"):
        op.execute(f"alter table {table} drop constraint {table}_pkey")
        op.execute(f"alter table {table} drop column id")
        op.execute(f"alter table {table} add primary key (user_id)")
    op.execute("alter table master_cv drop constraint master_cv_pkey")
    op.execute("alter table master_cv add primary key (user_id, version)")
    op.execute("alter table kv drop constraint kv_pkey")
    op.execute("alter table kv add primary key (user_id, key)")
    op.execute("alter table skill_notes drop constraint skill_notes_pkey")
    op.execute("alter table skill_notes add primary key (user_id, term, cv_version)")
    # The foreign keys that point at jobs(id) must go before the key they depend on.
    op.execute("alter table fit_reports drop constraint fit_reports_job_id_fkey")
    op.execute("alter table applications drop constraint applications_job_id_fkey")
    op.execute("alter table jobs drop constraint jobs_pkey")
    op.execute("alter table jobs drop constraint jobs_dedupe_key_key")
    op.execute("alter table jobs add primary key (user_id, id)")
    op.execute("alter table jobs add constraint jobs_user_dedupe_key unique (user_id, dedupe_key)")
    op.execute("alter table fit_reports drop constraint fit_reports_pkey")
    op.execute("alter table fit_reports add primary key (user_id, job_id)")
    op.execute(
        "alter table fit_reports add constraint fit_reports_job_fkey foreign key (user_id, job_id) "
        "references jobs (user_id, id) on delete cascade"
    )
    op.execute(
        "alter table applications add constraint applications_job_fkey foreign key (user_id, job_id) "
        "references jobs (user_id, id)"
    )
    for table in ("applications", "documents", "decisions", "intake_runs", "llm_calls"):
        op.create_index(f"ix_{table}_user_id", table, ["user_id"])


def _sqlite() -> None:
    """Rebuild the tables whose keys change, copying their rows; add user_id to the rest."""
    for table in ("documents", "decisions", "intake_runs", "llm_calls"):
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("user_id", sa.String(64), nullable=False, server_default=LOCAL))
        op.create_index(f"ix_{table}_user_id", table, ["user_id"])

    # The singletons and the composite-keyed tables. Each one is recreated under its new key.
    _rebuild(
        "contact",
        [
            sa.Column("user_id", sa.String(64), primary_key=True),
            sa.Column("email", sa.String(320), nullable=False),
            sa.Column("phone", sa.String(64)),
            sa.Column("address", sa.Text()),
        ],
        copy=["email", "phone", "address"],
    )
    _rebuild(
        "search_profile",
        [sa.Column("user_id", sa.String(64), primary_key=True), sa.Column("data", JSON, nullable=False)],
        copy=["data"],
    )
    _rebuild(
        "settings",
        [sa.Column("user_id", sa.String(64), primary_key=True), sa.Column("data", JSON, nullable=False)],
        copy=["data"],
    )
    _rebuild(
        "master_cv",
        [
            sa.Column("user_id", sa.String(64), primary_key=True),
            sa.Column("version", sa.Integer(), primary_key=True, autoincrement=False),
            sa.Column("data", JSON, nullable=False),
            sa.Column("saved_at", sa.String(32), nullable=False),
        ],
        copy=["version", "data", "saved_at"],
    )
    _rebuild(
        "kv",
        [
            sa.Column("user_id", sa.String(64), primary_key=True),
            sa.Column("key", sa.String(64), primary_key=True),
            sa.Column("value", JSON, nullable=False),
        ],
        copy=["key", "value"],
    )
    _rebuild(
        "skill_notes",
        [
            sa.Column("user_id", sa.String(64), primary_key=True),
            sa.Column("term", sa.String(200), primary_key=True),
            sa.Column("cv_version", sa.Integer(), primary_key=True),
            sa.Column("kind", sa.String(16), nullable=False),
            sa.Column("same_as", sa.String(200)),
            sa.Column("evidence", sa.Text()),
            sa.Column("family_note", sa.Text()),
            sa.Column("model", sa.String(128), nullable=False),
            sa.Column("created_at", sa.String(32), nullable=False),
        ],
        copy=["term", "cv_version", "kind", "same_as", "evidence", "family_note", "model", "created_at"],
    )
    _rebuild(
        "jobs",
        [
            sa.Column("user_id", sa.String(64), primary_key=True),
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("dedupe_key", sa.String(512), nullable=False),
            sa.Column("status", sa.String(32), nullable=False),
            sa.Column("title", sa.Text(), nullable=False),
            sa.Column("company", sa.Text(), nullable=False),
            sa.Column("posted_at", sa.String(32)),
            sa.Column("first_seen", sa.String(32), nullable=False),
            sa.Column("snoozed_until", sa.String(32)),
            sa.Column("data", JSON, nullable=False),
            sa.Column("questions", JSON, nullable=False),
            sa.UniqueConstraint("user_id", "dedupe_key"),
        ],
        copy=[
            "id",
            "dedupe_key",
            "status",
            "title",
            "company",
            "posted_at",
            "first_seen",
            "snoozed_until",
            "data",
            "questions",
        ],
    )
    _rebuild(
        "fit_reports",
        [
            sa.Column("user_id", sa.String(64), primary_key=True),
            sa.Column("job_id", sa.String(64), primary_key=True),
            sa.Column("evidence", JSON, nullable=False),
            sa.Column("model", sa.String(128), nullable=False),
            sa.Column("cv_version", sa.Integer()),
            sa.Column("cv_hash", sa.String(32)),
            sa.Column("job_hash", sa.String(32)),
            sa.Column("created_at", sa.String(32), nullable=False),
            sa.ForeignKeyConstraint(["user_id", "job_id"], ["jobs.user_id", "jobs.id"], ondelete="CASCADE"),
        ],
        copy=["job_id", "evidence", "model", "cv_version", "cv_hash", "job_hash", "created_at"],
    )
    _rebuild(
        "applications",
        [
            sa.Column("id", sa.String(80), primary_key=True),
            sa.Column("user_id", sa.String(64), nullable=False),
            sa.Column("job_id", sa.String(64), nullable=False),
            sa.Column("status", sa.String(32), nullable=False),
            sa.Column("created_at", sa.String(32), nullable=False),
            sa.Column("draft_started_at", sa.String(32)),
            sa.Column("draft_step", sa.String(16)),
            sa.Column("change_note", sa.Text()),
            sa.Column("approved_at", sa.String(32)),
            sa.Column("submitted_at", sa.String(32)),
            sa.Column("follow_up_at", sa.String(32)),
            sa.Column("interview_at", sa.String(32)),
            sa.Column("notes", sa.Text()),
            sa.ForeignKeyConstraint(["user_id", "job_id"], ["jobs.user_id", "jobs.id"]),
        ],
        copy=[
            "id",
            "job_id",
            "status",
            "created_at",
            "draft_started_at",
            "draft_step",
            "change_note",
            "approved_at",
            "submitted_at",
            "follow_up_at",
            "interview_at",
            "notes",
        ],
    )
    # Every existing row is the local account's.
    for table in ("contact", "search_profile", "settings", "master_cv", "kv", "skill_notes", "jobs", "fit_reports", "applications"):
        op.execute(f"update {table} set user_id = '{LOCAL}' where user_id is null")


def _rebuild(table: str, columns: list[sa.Column], *, copy: list[str]) -> None:
    """Recreate `table` under its new key and copy the rows across as the local account's.

    The new table is built under a temporary name, the old one dropped, and the new one renamed.
    Rows that already exist (every one, on upgrade) take `LOCAL` for their user_id.
    """
    names = ", ".join(copy)
    tmp = f"{table}__accounts"
    op.create_table(tmp, *columns)
    # `user_id` is set by hand: the old rows have no account, and the new table's key needs one.
    op.execute(f"insert into {tmp} (user_id, {names}) select '{LOCAL}', {names} from {table}")
    op.drop_table(table)
    op.rename_table(tmp, table)
    # Indexes on the rebuilt table, under the names the models use.
    if table == "skill_notes":
        op.create_index("ix_skill_notes_created_at", table, ["created_at"])
    if table == "jobs":
        op.create_index("ix_jobs_status", table, ["status"])
    if table == "applications":
        for col in ("user_id", "job_id", "status"):
            op.create_index(f"ix_{table}_{col}", table, [col])


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "users",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("email", sa.String(320)),
        sa.Column("is_admin", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.String(32), nullable=False),
    )
    op.execute(f"insert into users (id, email, is_admin, created_at) values ('{LOCAL}', null, true, '{EPOCH}')")
    if op.get_bind().dialect.name == "postgresql":
        _postgres()
    else:
        _sqlite()
        # The rebuilt tables are checked before anything else reads them: a row that points at
        # nothing would mean the copy lost something.
        broken = op.get_bind().exec_driver_sql("pragma foreign_key_check").fetchall()
        if broken:
            raise RuntimeError(f"0020 left rows pointing at nothing: {broken[:5]}")
    # The application-id counter is shared by every account, so it moves to the platform's owner
    # rather than staying with the local account, where a second account would start again at 1.
    op.execute("insert into kv (user_id, key, value) select '_platform', key, value from kv where user_id = 'local' and key = 'counter'")


def downgrade() -> None:
    """Downgrade schema: the accounts are not unpicked. A single account's data stays whole."""
    raise NotImplementedError("0020 is not reversible: several accounts' rows would merge back into one key.")

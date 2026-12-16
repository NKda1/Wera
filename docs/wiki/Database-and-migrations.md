# Database and migrations

WERA's data is in Postgres; SQLite exists only for the unit tests. One schema serves both, built by Alembic from the SQLAlchemy models in `wera_agent/db/models.py`.

## Where the data lives

| Database | Used for | URL |
|---|---|---|
| **Supabase Postgres** | The hosted beta's app data since 1 Dec (SPEC 3.44), through the **session pooler** on port 5432. The direct host is IPv6-only | `DATABASE_URL` |
| Local Postgres 17, `wera` | A self-hosted install's app data (the default when `DATABASE_URL` is unset) | `postgresql://localhost/wera` |
| Local `wera_demo` | Demo mode | `DEMO_DATABASE_URL` |
| `<db>_eval` | Eval scratch data: a sibling database made on demand and wiped per run, never a schema inside the real one | derived from `DATABASE_URL` |
| Local `wera_test` | The Postgres test lane, wiped per test | `WERA_TEST_DATABASE_URL` |
| Local telemetry database | The Logfire archive (`telemetry.records`). Hosted, it must be set: telemetry never goes to Supabase | `TELEMETRY_DATABASE_URL` |
| SQLite file per test | The unit tests (`tests/conftest.py`) | set by the tests |

LangGraph's checkpoint tables (the gate threads) live in the app database beside the rows. On Supabase, `pgvector` and `pg_cron` are installed and `pgmq` is available.

**The engine** (`db/session.py:make_engine`): psycopg 3 (`postgresql+psycopg`), `pool_pre_ping`, `DB_POOL_SIZE` (5) + `DB_MAX_OVERFLOW` (5) connections per API worker, and a 10-second connect timeout, so an unreachable database fails start-up with "Can't reach the database at … Is a VPN on, or the password out of date?" instead of hanging. On SQLite: WAL, foreign keys on, a 15-second busy timeout; scoring and the side channels run one at a time there because SQLite has one writer.

## Portability rules

- **Queries are dialect-neutral.** Use the JSON column's own operators through SQLAlchemy, never a dialect's functions such as SQLite's `json_extract`.
- `_Json` is JSON on SQLite and JSONB on Postgres; `_Text` and `_Json` **strip NUL characters** on the way in, because Postgres refuses them and a scraped page can carry one.
- Most state lives in a `data` JSON column holding the whole Pydantic contract (`jobs.data` is the `Job`). A field the database needs to filter or sort on gets promoted to a column, as `status`, `first_seen` and `posted_at` were.
- Timestamps are ISO strings (`Iso` columns), compared as strings.

## Tables

| Table | Scope | Holds |
|---|---|---|
| `users` | global | Accounts; `role` (`user`/`admin`, from `ADMIN_EMAILS` for a confirmed address) and `email_verified` (0031, M42) |
| `master_cv`, `contact`, `search_profile`, `settings`, `job_preferences`, `master_letter` | per account | The CV (versioned), contact details kept apart from it, the search profile, settings, the Job Type QA answers, the master cover letter |
| `jobs` | per account | Every job the account found, including hidden ones (in `legacy` matcher mode), with the `Job` contract in `data`. On Postgres also `brief`, a generated light copy (0028), and `posting_id`, the corpus posting it was matched from (0030; no foreign key, since closed postings are pruned) |
| `fit_reports` | per account | Sub-scores and evidence, and the cache key (`model`, `cv_version`, `cv_hash`, `job_hash`) |
| `applications`, `documents`, `decisions` | per account | Packs, their versioned documents, every Gate 1 and Gate 2 decision |
| `intake_runs`, `llm_calls` | per account | Runs with their progress and log; model-call metadata (never prompt or reply text) |
| `job_signals`, `skill_notes` | per account | Near-miss keywords for Upskills; Upskills analyst labels |
| `account_watches` | per account | The boards an account watches |
| `companies` | global | ATS boards, with the crawler's columns (`next_due_at`, `lease_until`, `etag`, `last_modified`, `body_hash`, `change_rate`, `last_changed_at`, 0029) |
| `postings` | global | The shared corpus (0029, M32): one row per posting, keyed by `dedupe.key_for`, `source_kind` `ats` or `feed`, the description in its own column, float16 title and text vectors (768 B). Indexes: open postings by country, by board, a `(changed_at, id)` watermark, and a partial queue of postings still to embed |
| `match_queue` | global, one row per account | The matcher's queue (0030, M34): `due_at`, `lease_until`, `attempts`, `last_error`, and the account's watermark in the corpus (`watermark_at`, `watermark_id`) |
| `admin_audit` | global | One row per admin action: `jobs.clear`, `role.grant`/`role.revoke`, `budget.set` (0031, M42). See [Security and admin](Security-and-admin.md) |
| `job_runs` | global, with a nullable `account` column | One row per scheduled job run, and per account for the per-account passes (0032, M44): `job`, `started_at`, `finished_at`, `status` (`ok`, `failed`, `skipped`, `missed`), `error`, `detail` (counts). Read by the watchdog and the start-up catch-ups |
| `crawl_cache` | global | The Firecrawl cache |
| `provider_calls_daily` | global, with an `account` column | Provider calls and refusals per day |
| `kv` | keyed explicitly | Small state: discovery clocks, the id counter (owned by `_platform`), recheck results |

Postgres also has the `analytics` schema (views over `public` with the JSON flattened, and `fit_totals`) and the `telemetry` schema, both from migration 0011 and Postgres-only. See [Telemetry](Telemetry.md).

## Account scoping

Every per-account table has a `user_id`, and the session layer scopes every query without being asked (`db/session.py`):

- **`ACCOUNT_OWNED`** lists those models. A `do_orm_execute` listener adds `user_id = <account in context>` to every select, update and delete on them, including column-only selects such as `select(func.sum(LlmCallRow.cost_usd))`. A `before_flush` listener stamps new rows with the session's account.
- The account comes from `tenancy.current_user()`, set per request by the agent's middleware (`acting_for`), or fixed for a unit of work by `transaction(account)`.
- **`owned(session, Model, *key)`** reads one row for the current account: `owned(s, JobRow, job_id)`, or `owned(s, SettingsRow)` for a one-row-per-account table.
- A statement that must see every account opts out with `.execution_options(all_accounts=True)`. Use it only for platform work (the scheduler listing accounts, retirement reading every account's pins).
- Work handed to a thread pool must be wrapped in `tenancy.carried`, or it runs as `local`.

A new per-account table must be added to `ACCOUNT_OWNED`, with `user_id` in its primary key or indexed. Forgetting it leaks rows between accounts; there is no RLS policy to catch it (see below).

## Row-level security

The agent is the only reader of these tables and connects as the owner. So the posture is **RLS on with no policy, and no grants to Supabase's API roles**. `migrate.secure_public_schema`, called by `wera prepare` on every start (after LangGraph has created its checkpoint tables), on Postgres where the roles `anon` and `authenticated` exist:

1. enables RLS on every table in `public` that doesn't have it;
2. revokes everything on all tables and sequences in `public` from `anon` and `authenticated`;
3. revokes Supabase's default privileges for future tables.

It is idempotent, and a table added later is covered on the first start after its migration. The publishable key in the web bundle can therefore read nothing through PostgREST. RLS does not separate accounts from each other; the session-layer scoping above does.

## Migrations

Alembic, in `services/agent/migrations/`. The database URL always comes from WERA's settings, never from `alembic.ini`; `render_as_batch=True` lets SQLite rebuild tables; the SQLite run switches foreign keys off around the migration. Applied by `wera prepare` (what `pnpm dev` and the container run), by `wera migrate`, and on start-up of a single `wera serve` without `WERA_PREPARED`.

Revisions run `0001` to `0032`. The newest:

| Revision | Adds | Changes existing rows? |
|---|---|---|
| `0030_match_queue` (M34, 9 Dec) | `jobs.posting_id` (nullable, indexed) and the `match_queue` table | No; with `matcher.mode: legacy` nothing reads or writes either |
| `0031_roles_admin_audit` (M42, 15 Dec) | `users.role`, `users.email_verified` and the `admin_audit` table | Backfills `role` from `is_admin` |
| `0032_job_runs` (M44, 15 Dec) | The `job_runs` table and its `(job, started_at)` index | No |

### Writing a migration

1. **Change the model** in `db/models.py` (unless the change is Postgres-only DDL; see step 4).
2. **Add the file** `migrations/versions/NNNN_short_name.py`, with `revision = "NNNN"` and `down_revision` the previous number. Copy the latest file as a template, or run `uv run alembic revision -m "…"` from `services/agent/` (a post-write hook runs ruff). The docstring says what changes and why, with the date — the existing ones are the model.
3. **Portable operations**: `op.create_table`, `op.create_index`, and `op.batch_alter_table` for column changes. JSON columns as `sa.JSON().with_variant(postgresql.JSONB(), "postgresql")`. A partial index declares both `postgresql_where` and `sqlite_where` (as 0025 does).
4. **Postgres-only DDL is dialect-guarded**, as `0028_jobs_brief.py` does for a stored generated column:

   ```python
   def upgrade() -> None:
       if op.get_bind().dialect.name != "postgresql":
           return
       op.execute("ALTER TABLE jobs ADD COLUMN brief jsonb GENERATED ALWAYS AS (data - 'descriptionMd' - 'descriptionView') STORED")


   def downgrade() -> None:
       if op.get_bind().dialect.name != "postgresql":
           return
       op.execute("ALTER TABLE jobs DROP COLUMN brief")
   ```

   Such a column is deliberately **not** in the models, so copies that go through the models (`wera db import-sqlite`, the eval databases) leave it alone; the SQLite path computes the same thing in its query (`Store._jobs_without_description` uses `json_remove`). Readers go through `db.light.light_field`, which reads `brief` on Postgres and the full `data` elsewhere (SPEC 3.58 moved `known_apply_urls`, `_fit_hidden_rows` and `company_import._open_jobs` onto it). **List such a column in `models.MIGRATION_ONLY_COLUMNS`** (today only `("jobs", "brief")`): the migrations-match-models check (`tests/test_platform.py`) skips what is listed there, and fails on anything else the migrations have and the models don't. Think about lock time: adding a stored generated column rewrites the table under its lock.
5. **A new table** needs nothing for RLS (the next start covers it). A per-account one needs `ACCOUNT_OWNED` (above).
6. **Regenerate the committed copies**: `uv run wera supabase` rewrites `supabase/schema.sql` from the models (a reference export; Alembic is what builds the database), and `uv run wera schemas` if a Pydantic contract changed. CI fails if either is stale (`--check`).
7. **Test both directions on both dialects**: the SQLite suite, then `WERA_TEST_DATABASE_URL=… uv run pytest -q`. CI applies every migration to an empty `pgvector/pgvector:pg17` database twice (the second run must be a no-op) and runs the suite on it. Code that uses `FOR UPDATE SKIP LOCKED` (the crawler's and the matcher's claims) is tested only in the Postgres lane (`needs_postgres`).

   **The idle-in-transaction pitfall.** On Postgres, a test session that is left open with rows read or locked — the `store` fixture holds one transaction for the whole test, and a claim test deliberately leaves `first` uncommitted — sits *idle in transaction* holding its locks. Code under test that opens its own connection then waits on those rows (or a `SKIP LOCKED` claim quietly skips them), and the next test's per-test wipe (`DROP SCHEMA … CASCADE` in `conftest._wipe_postgres`) waits on the same locks, so the suite hangs rather than fails. For code that opens its own transactions, use the `migrated` fixture and short `with transaction()` blocks instead of `store`; where a test must hold locks on purpose, set `SET LOCAL lock_timeout = '2s'` on the other session (as `test_crawler_schedule.py` does) and commit or close both sessions before the test ends. On SQLite the same mistake shows up as a second writer waiting out `busy_timeout` and failing.
8. **Data changes** go in their own migration and must be safe to run on a database that already has them.

`wera reset` deletes and re-seeds the current mode's database (it asks first for the real one, and keeps the `telemetry` schema).

## Backups

- `nightly-backup` at 03:00 runs `pg_dump --format=custom --no-owner` against `DATABASE_URL` (the `postings` corpus as its schema only, `--exclude-table-data`: it can be crawled again) into `data/backups/wera-<YYYYMMDD-HHMM>.dump`, written as `.partial` and renamed only when complete, keeping 14 days (`db/backup.py`). The password is passed in `PGPASSWORD`, never on the command line. It needs `pg_dump` on `PATH` and a Postgres `DATABASE_URL`; a failure is logged, never raised.
- On demand: `uv run wera db backup`.
- Restore into an empty database:

  ```bash
  createdb wera_restored
  pg_restore --dbname=wera_restored --no-owner data/backups/wera-20261112-0300.dump
  ```

- Supabase keeps its own backups by plan; the nightly dump is the copy WERA controls.
- **Off the host (15 Dec, M48).** After the dump, the same job copies it to `s3://$WERA_BACKUP_BUCKET/$WERA_BACKUP_PREFIX/YYYY-MM-DD.dump` with SSE-S3 (`db/backup.py` `nightly`/`upload`, boto3). A `backup-upload` row in `job_runs` says `ok` (with the key), `skipped` (no bucket set) or `failed` (and the backup job fails too, so the admins get the alert; the local dump is kept). `wera db backup` uploads as well. `wera backup list` shows both copies; `wera backup restore --from <path|key|s3://…|YYYY-MM-DD> --to <url>` restores one with `pg_restore --no-owner --no-privileges` after you type the target's database name, and refuses `DATABASE_URL` itself without `--i-know`. The bucket, its 14-day lifecycle rule, the IAM policy and the restore drill: [Deploying](Deploying.md#backups-and-the-restore-drill).
- An old SQLite install moves in with `uv run wera db import-sqlite <file> [--dry-run]`: read-only on the source, refuses a target that isn't empty, copies the gate threads too, and compares both before reporting success.

## Looking at the data

Connect as a SELECT-only role (`WERA_READONLY_URL`) for notebooks and GUIs, never as the app role. On a network where the pooler is blocked, the Supabase SQL editor or its MCP `execute_sql` still works over HTTPS for read-only queries.

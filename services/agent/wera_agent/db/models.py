"""Tables (ARCHITECTURE §5). One schema for SQLite (default, zero setup) and Postgres.

Rows keep the fields WERA queries on as columns and the rest of each contract as JSON, so a
Pydantic model round-trips through one `data` column without a migration per field.
"""

from datetime import date
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from ..clock import iso, parse_ms
from ..tenancy import current_user


# Who owns a row. Filled from the acting account on insert (`current_user`), so no caller passes it.
def _owner() -> str:
    return current_user()


def _without_nul(value: Any) -> Any:
    """`value` with every NUL character taken out of every string in it.

    Postgres refuses a NUL in `text` and a `\\u0000` in `jsonb`, and a scraped page can carry one;
    SQLite stores either without complaint. Stripped on the way in, so one stray byte in a posting
    can't fail the transaction that saves a whole search's jobs.
    """
    if isinstance(value, str):
        return value.replace("\x00", "") if "\x00" in value else value
    if isinstance(value, dict):
        return {_without_nul(k): _without_nul(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_without_nul(v) for v in value]
    return value


class _Json(TypeDecorator):
    """JSON on SQLite, JSONB on Postgres, and never a NUL."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):  # noqa: ANN001, ANN201 — SQLAlchemy's signature
        return dialect.type_descriptor(JSONB() if dialect.name == "postgresql" else JSON())

    def process_bind_param(self, value, dialect):  # noqa: ANN001, ANN201
        return _without_nul(value)


class _Text(TypeDecorator):
    """`text` that never holds a NUL, for the columns copied off other people's pages."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):  # noqa: ANN001, ANN201
        return _without_nul(value)


Json = _Json()
Iso = String(32)  # ISO 8601 UTC timestamps, as JavaScript's toISOString() writes them


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: Json, list[Any]: Json}


class UserRow(Base):
    """An account (Phase 3 M2). Self-hosted WERA has one, `local`, and it is the admin."""

    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str | None] = mapped_column(String(320))
    # 15 Dec (M42): kept for compatibility and in step with `role`, which is what is read now.
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[str] = mapped_column(Iso)
    # 15 Dec (M42, migration 0031): "user" or "admin". Granted and revoked from `ADMIN_EMAILS`, on start
    # and on each sign-in, and only for an address the sign-in says is confirmed (`email_verified`).
    role: Mapped[str] = mapped_column(String(16), default="user")
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    # 15 Dec (M47, migration 0035): "beta", "standard" or "pro" (`services/plans.py`); every account is on
    # "beta" during the beta. Set only through `plans.set_plan` (the admin page now, Stripe next).
    plan: Mapped[str] = mapped_column(String(32), default="beta")
    plan_changed_at: Mapped[str | None] = mapped_column(Iso)


class MasterCvRow(Base):
    """Every saved version is kept (CV-05), so packs can say which version they came from."""

    __tablename__ = "master_cv"
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_owner)
    version: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    data: Mapped[dict[str, Any]]
    saved_at: Mapped[str] = mapped_column(Iso)


class ContactRow(Base):
    """CV-06: contact details live apart from the CV and are never sent to a model."""

    __tablename__ = "contact"
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_owner)
    email: Mapped[str] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(64))
    address: Mapped[str | None] = mapped_column(Text)


class ProfileRow(Base):
    __tablename__ = "search_profile"
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_owner)
    data: Mapped[dict[str, Any]]


class SettingsRow(Base):
    """Non-secret settings only. Keys live in the environment (SET-07)."""

    __tablename__ = "settings"
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_owner)
    data: Mapped[dict[str, Any]]


# 4 Dec (0025): a job hidden as a near miss (`filters.NEAR_MISS`, whose text this repeats — a test
# holds them equal), as SQL. Written out, not built with bound values, so Postgres can match it to
# the partial index below: the Jobs screen's near-miss sample read every hidden job's JSON (~3,400
# rows, 3.4 s) to find a handful.
# Columns a migration adds on Postgres alone and the models leave out on purpose, so SQLite and
# every copy through the models never see them (9 Dec): `jobs.brief`, migration 0028.
MIGRATION_ONLY_COLUMNS = frozenset({("jobs", "brief")})
NEAR_MISS_SQL = "coalesce(data ->> 'hiddenReason', '') LIKE '%Close to your titles, but not one of them%'"


class JobRow(Base):
    __tablename__ = "jobs"
    # Per account (M2): two accounts can find the same posting, so a job is the account's own row.
    __table_args__ = (
        UniqueConstraint("user_id", "dedupe_key"),  # REL-02, per account
        # 4 Dec (0025): one account's jobs of one status, newest first, read from the index.
        Index("ix_jobs_user_status_seen", "user_id", "status", "first_seen"),
        Index(
            "ix_jobs_hidden_near",
            "user_id",
            "first_seen",
            postgresql_where=text(f"status = 'hidden' AND {NEAR_MISS_SQL}"),
            sqlite_where=text(f"status = 'hidden' AND {NEAR_MISS_SQL}"),
        ),
    )
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_owner)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String(512))
    status: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(_Text)
    company: Mapped[str] = mapped_column(_Text)
    posted_at: Mapped[str | None] = mapped_column(Iso)
    first_seen: Mapped[str] = mapped_column(Iso)
    snoozed_until: Mapped[str | None] = mapped_column(Iso)
    data: Mapped[dict[str, Any]]  # the full Job contract
    questions: Mapped[list[Any]]  # application-form questions (ANS-01)
    # 9 Dec (M34, migration 0030): the corpus posting this job was matched from (`postings.id`), when it
    # was. No foreign key: closed postings are pruned, and the account's job outlives them.
    posting_id: Mapped[int | None] = mapped_column(Integer, index=True)


class FitReportRow(Base):
    """Model output only (sub-scores and evidence). Totals are computed in code on read (MATCH-04)."""

    __tablename__ = "fit_reports"
    __table_args__ = (ForeignKeyConstraint(["user_id", "job_id"], ["jobs.user_id", "jobs.id"], ondelete="CASCADE"),)
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_owner)
    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    evidence: Mapped[dict[str, Any]]
    model: Mapped[str] = mapped_column(String(128))
    cv_version: Mapped[int | None] = mapped_column(Integer)
    # 18 Nov: what the scorer read of the CV (`fit.scoring_fingerprint`). The cache key when both
    # sides have one, so a CV save that changes nothing the scorer reads keeps the score; the
    # version is the key only for scores written before this existed. Migration 0016.
    cv_hash: Mapped[str | None] = mapped_column(String(32))
    # COST-04: with the CV and the model, this is the whole cache key. A job whose description
    # changed is a different job to score.
    job_hash: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[str] = mapped_column(Iso)


class ApplicationRow(Base):
    __tablename__ = "applications"
    # 20 Dec (0037): the foreign key's columns indexed, as Supabase's advisor asked.
    __table_args__ = (
        ForeignKeyConstraint(["user_id", "job_id"], ["jobs.user_id", "jobs.id"]),
        Index("ix_applications_user_job", "user_id", "job_id"),
    )
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True, default=_owner)
    job_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    created_at: Mapped[str] = mapped_column(Iso)
    draft_started_at: Mapped[str | None] = mapped_column(Iso)
    # Which document the graph is drafting. Phase 1 inferred this from elapsed time; a real
    # node writes it now, and the review screen polls it (PERF-03).
    draft_step: Mapped[str | None] = mapped_column(String(16))
    change_note: Mapped[str | None] = mapped_column(Text)
    approved_at: Mapped[str | None] = mapped_column(Iso)
    submitted_at: Mapped[str | None] = mapped_column(Iso)
    follow_up_at: Mapped[str | None] = mapped_column(Iso)
    # The next interview, set by the person on the tracker (TRK-04, 23 Nov; migration 0019).
    interview_at: Mapped[str | None] = mapped_column(Iso)
    notes: Mapped[str | None] = mapped_column(Text)


class DocumentRow(Base):
    """Pack documents. Every edit is a new version (G2-02); the highest version is current."""

    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("application_id", "kind", "version"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True, default=_owner)
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # cv · letter · ats · answers
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[dict[str, Any]]
    created_at: Mapped[str] = mapped_column(Iso)


class DecisionRow(Base):
    """Every Gate 1 and Gate 2 decision, so weights can be refit later (MATCH-06)."""

    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True, default=_owner)
    job_id: Mapped[str] = mapped_column(String(64), index=True)
    gate: Mapped[int] = mapped_column(Integer)
    decision: Mapped[str] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[str] = mapped_column(Iso)
    # MATCH-11 (15 Nov): what learning reads. The reason as a code, separate from the free text;
    # the CV version and fit total it was decided against; and a snapshot of the job (title
    # tokens, sub-scores, place, pay, source), because the job row doesn't outlive a CV upload
    # and the decision now does. Null on decisions before 0013.
    reason_code: Mapped[str | None] = mapped_column(String(32))
    cv_version: Mapped[int | None] = mapped_column(Integer)
    fit_total: Mapped[float | None] = mapped_column(Float)
    features: Mapped[dict[str, Any] | None]
    # 20 Dec (Phase 2, 0036): the ad the decision was made on, cut as `fit.score` reads it
    # (`job_description_limit`), and the corpus posting it came from — so a decision can be scored
    # again after the job row is gone (per-account evals). Null when the job had no description.
    posting_id: Mapped[int | None] = mapped_column(Integer)
    ad: Mapped[str | None] = mapped_column(Text)


class IntakeRunRow(Base):
    __tablename__ = "intake_runs"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True, default=_owner)
    channel: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), index=True)
    started_at: Mapped[str] = mapped_column(Iso)
    finished_at: Mapped[str | None] = mapped_column(Iso)
    progress: Mapped[float] = mapped_column(Float, default=0)
    # Which part of the run is happening, and where it is within that part. Scoring is where
    # almost all of a real run's time goes — 40 jobs at ~11s each — and until these existed the
    # screen had nothing to show for it but a sentence that never changed.
    phase: Mapped[str] = mapped_column(String(16), default="searching")
    # What it is doing inside that phase, in words: which board, which job. `phase` is a short
    # enum and has to cover twenty queries or forty jobs with one value, so on its own it stops
    # changing for minutes at a time — which reads as a stuck process however much the bar moves.
    detail: Mapped[str | None] = mapped_column(String(200))
    done: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer, default=0)
    queries: Mapped[int] = mapped_column(Integer, default=0)
    results: Mapped[int] = mapped_column(Integer, default=0)
    new_jobs: Mapped[int] = mapped_column(Integer, default=0)
    credits_used: Mapped[int] = mapped_column(Integer, default=0)
    # SRCH-10: what the crawl cache answered for free, in the same units as `credits_used`. Kept
    # beside it rather than folded into it because the two are different facts — one is what the
    # invoice will say, the other is what it would have said.
    credits_saved: Mapped[int] = mapped_column(Integer, default=0)
    # SRCH-05: pages read for nothing by `sources.extract`, against pages that still needed a
    # paid Firecrawl scrape. The ratio is the only honest measure of whether the local ladder is
    # earning its keep — see migration 0008.
    local_pages: Mapped[int] = mapped_column(Integer, default=0)
    fallback_pages: Mapped[int] = mapped_column(Integer, default=0)
    # SRCH-26: postings found and left in the queue for "Find more" — migration 0010.
    queued: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[list[Any]]
    # While a run is going, a demo run's planned length (its progress bar); once it has finished,
    # how long it took. `finish` sets both ends, so the column never holds a made-up number after.
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    settled: Mapped[bool] = mapped_column(Boolean, default=False)
    # UX-01 (17 Nov): how far through its current step the run is, 0–1, beside `progress` for the
    # whole run; and the steps it has finished, each `{at, phase, message, ms}` — migration 0015.
    stage_progress: Mapped[float] = mapped_column(Float, default=0)
    log: Mapped[list[Any]] = mapped_column(default=list)
    # 31 Nov: what the run was refused, in words the run row shows ("your share of the day is used"),
    # from the day's refusals taken across the run. Migration 0022.
    refusals: Mapped[list[Any]] = mapped_column(default=list)

    def finish(self, at_ms: int) -> None:
        """Stamp the run finished at `at_ms`, and record how long it really took."""
        self.finished_at = iso(at_ms)
        self.duration_ms = max(0, at_ms - parse_ms(self.started_at))


# 15 Dec (M45): the rollup's one-row-per-key index, and its account expression (null reads as '').
PROVIDER_DAY_INDEX = "uq_provider_calls_daily_key"
PROVIDER_DAY_ACCOUNT = "coalesce(account, '')"


class ProviderCallsDailyRow(Base):
    """Phase 6 (31 Nov): what each provider was asked and refused, per UTC day.

    One row per (day, provider, account). An account's row is written as its calls and refusals happen;
    the row with `account` null is the day's total, written at midnight from the Redis meters
    (`services.provider_rollups`). `refusals` counts the calls the guard turned away, so a day's budget
    can be read against what it cost. Joined with `llm_calls` spend in the `provider_spend_daily` view.
    """

    __tablename__ = "provider_calls_daily"
    # 15 Dec (M45): one row per (day, provider, account), the day's total (account null) included — an
    # expression index, since a plain unique index counts every null as different. Writes are
    # `INSERT … ON CONFLICT DO UPDATE` on it (`services.provider_rollups`). Migration 0033.
    __table_args__ = (Index(PROVIDER_DAY_INDEX, "day", "provider", text(PROVIDER_DAY_ACCOUNT), unique=True),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    day: Mapped[str] = mapped_column(String(10), index=True)  # ISO date, UTC
    provider: Mapped[str] = mapped_column(String(32), index=True)
    account: Mapped[str | None] = mapped_column(String(64), index=True)  # null: the day's total
    calls: Mapped[int] = mapped_column(Integer, default=0)
    refusals: Mapped[int] = mapped_column(Integer, default=0)
    # 15 Dec (M45): calls that failed after their retries (a 5xx, a dropped connection, any other non-2xx),
    # calls answered 429, the milliseconds the sent calls took between them, and the breaker's openings.
    failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    rate_limited: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    latency_ms_sum: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    breaker_trips: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class LlmCallRow(Base):
    """One row per model call, for the weekly budget (COST-01) and the spend figure (SET-06).

    PRIV-03: metadata only. No prompt text, no completion text, no error body from the
    provider — just the task, the model, token counts, cost, latency and a sanitised code.
    """

    __tablename__ = "llm_calls"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True, default=_owner)
    task: Mapped[str] = mapped_column(String(32), index=True)
    tier: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(128))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    code: Mapped[str | None] = mapped_column(String(32))
    # Which fields a rejected reply got wrong, from `gateway._problem_fields`. Field paths and
    # rule names only — never a value — so this stays inside PRIV-03 while making a systematic
    # schema failure visible in the one place someone will look for it. Without it, "this task
    # fails its first attempt every time" and "this task is occasionally flaky" are the same row.
    detail: Mapped[str | None] = mapped_column(String(300))
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    called_at: Mapped[str] = mapped_column(Iso, index=True)
    # The trace the call was made in, as Logfire writes trace ids (32 hex characters), so a call
    # joins the run or request around it — in Logfire, and in `telemetry.records` (OBS-02).
    trace_id: Mapped[str | None] = mapped_column(String(32), index=True)
    # Of `input_tokens`, those the provider served from its prompt cache; of `output_tokens`, those
    # spent thinking. Null when the provider didn't say (and on every row before 0012).
    cached_tokens: Mapped[int | None] = mapped_column(Integer)
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer)


class KvRow(Base):
    """Small bits of app state: channel stats, id counter, the last run's new jobs."""

    __tablename__ = "kv"
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_owner)
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(Json)


class CrawlCacheRow(Base):
    """SRCH-10: what the last crawl paid Firecrawl for, kept for a day or two.

    Not a store. Every row has an expiry and nothing here is a source of truth — a job that
    matters is in `jobs`, and losing this table costs credits rather than data. It gets its own
    table rather than a `kv` key because the payloads are whole job descriptions and the
    lookups are per URL: one JSON blob would mean reading and rewriting every cached page to
    read one of them.
    """

    __tablename__ = "crawl_cache"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)  # sha256 of the request
    kind: Mapped[str] = mapped_column(String(16), index=True)  # "search" | "card"
    # Always an object, never a bare null: a page WERA read but found no job on is cached as
    # `{"card": null}`, and that has to be distinguishable from a key that isn't here at all.
    payload: Mapped[dict[str, Any]]
    stored_at: Mapped[str] = mapped_column(Iso)
    expires_at: Mapped[str] = mapped_column(Iso, index=True)


class JobSignalRow(Base):
    """UPSK-06 (20 Nov): what a job the CV nearly matched asks for, read for Upskills.

    A near miss is a job the title rule dropped — an API lead never read, or a saved job hidden as
    "Not one of your target titles" — that is still close to the CV. Its keywords and degree ask
    are extracted once (`keywords.extract`, fast tier) and kept here; Upskills counts them at half
    a scored job's weight. One row per posting (`key`, the URL hash `targets.url_key` gives), so a
    posting two searches nearly matched is read once. Migration 0017.

    3 Dec: one account's (migration 0024). A near miss is chosen by that account's CV similarity
    from that account's searches and hidden jobs, and `job_id` names that account's job, so the
    table was never a shared cache: without `user_id` every account's Upskills, title suggestions
    and analyst vocabulary read every other account's near misses. Keyed (user_id, key), so two
    accounts nearly matching one posting each keep their own row.
    """

    __tablename__ = "job_signals"
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_owner)
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    url: Mapped[str | None] = mapped_column(_Text)
    # The saved job it was read from, when it was one; None for an API lead.
    job_id: Mapped[str | None] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(_Text)
    company: Mapped[str] = mapped_column(_Text)
    # "lead" (an API's snippet) or "saved" (a saved job's whole description).
    source: Mapped[str] = mapped_column(String(16))
    similarity: Mapped[float | None] = mapped_column(Float)
    keywords: Mapped[list[Any]]
    education: Mapped[dict[str, Any] | None] = mapped_column(Json)
    job_hash: Mapped[str | None] = mapped_column(String(32))
    seen_at: Mapped[str] = mapped_column(Iso, index=True)


class SkillNoteRow(Base):
    """UPSK-08 (22 Nov): what the Upskills analyst said about one gap term, for one CV version.

    `term` is the term's group key (`vocab.group_key`), the key Upskills counts it under. `kind`
    is skill, qualification, tool or trait; `same_as` the group key of a term in the same report
    it is a spelling of, when the vocabulary missed it; `evidence` one short line on what would
    close the gap; `family_note` an optional word on who asks. Applied in code (`upskills.report`),
    which checks every field again. Written once per term and CV version, so a term is never sent
    twice. Migration 0018.
    """

    __tablename__ = "skill_notes"
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_owner)
    term: Mapped[str] = mapped_column(String(200), primary_key=True)
    cv_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    same_as: Mapped[str | None] = mapped_column(String(200))
    evidence: Mapped[str | None] = mapped_column(_Text)
    family_note: Mapped[str | None] = mapped_column(_Text)
    model: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[str] = mapped_column(Iso, index=True)


class CompanyRow(Base):
    """ATS-05 (30 Nov): one employer board WERA knows about, shared by every account. Migration 0021.

    Global, like `crawl_cache`: a board's feed is the same for everyone, so it is fetched once
    however many accounts watch it, and it is tagged once. Who watches it is `AccountWatchRow`.

    Discovery adds and refreshes rows and never deletes one. A board is retired (`enabled` false)
    only after `retire_after_failures` failed fetches in a row, and never when it is manual or
    pinned. `industry_code` is a NACE Rev. 2 section letter, a label for grouping; null until the
    classifier has tagged it. `role_families` and `countries` are lists (JSON). `last_status` is
    "ok" or the failure's reason, and `last_job_count` the postings the last fetch read.
    """

    __tablename__ = "companies"
    vendor: Mapped[str] = mapped_column(String(16), primary_key=True)
    token: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(_Text)
    industry_code: Mapped[str | None] = mapped_column(String(1), index=True)
    industry_label: Mapped[str | None] = mapped_column(String(120))
    role_families: Mapped[list[Any]] = mapped_column(default=list)
    countries: Mapped[list[Any]] = mapped_column(default=list)
    matched_title: Mapped[str | None] = mapped_column(_Text)
    discovered_on: Mapped[date | None] = mapped_column(Date)
    # "discovery" (found by a search), "manual" (hand-pinned in companies.yaml), "import", "jobs"
    # (seen on a stored job's own ATS identity).
    source: Mapped[str] = mapped_column(String(16))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # A person's record that they read this vendor's terms. Null until they do (SRCH-34's rule).
    terms_reviewed_on: Mapped[date | None] = mapped_column(Date)
    last_checked_at: Mapped[str | None] = mapped_column(Iso)
    last_status: Mapped[str | None] = mapped_column(String(32))
    last_job_count: Mapped[int | None] = mapped_column(Integer)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    # 8 Dec (M32, migration 0029): the crawler's schedule for this board (`crawler.schedule`). Due when
    # `next_due_at` has passed, or is null (no crawl has seen it); held by one worker until `lease_until`.
    # `body_hash` is the last answer's digest, so an unchanged board writes no postings; `change_rate` is
    # how often a fetch finds it changed (an EWMA, 0–1), which sets the interval to the next fetch.
    # `etag` and `last_modified` are only stored, for a conditional GET where a probe saw a 304.
    next_due_at: Mapped[str | None] = mapped_column(Iso, index=True)
    lease_until: Mapped[str | None] = mapped_column(Iso)
    etag: Mapped[str | None] = mapped_column(String(256))
    last_modified: Mapped[str | None] = mapped_column(String(64))
    body_hash: Mapped[str | None] = mapped_column(String(32))
    change_rate: Mapped[float | None] = mapped_column(Float)
    last_changed_at: Mapped[str | None] = mapped_column(Iso)


# 8 Dec (0029): an open posting, as SQL, for the partial indexes below and the reads they serve; and an
# open posting the embed pass hasn't reached, which `crawler.embed.pending` writes out the same way.
OPEN_POSTING_SQL = "closed_at IS NULL"
UNEMBEDDED_SQL = "text_vec IS NULL AND closed_at IS NULL"


class PostingRow(Base):
    """M32 (8 Dec): one posting in the shared corpus, however many accounts it suits. Migration 0029.

    Global, like `companies`: the crawler reads each board once and keeps each of its postings once,
    keyed by `dedupe.key_for` (an ATS posting's own identity). A row is written only when the posting
    is new, when its content changes (`content_hash`), or when it closes (`closed_at`; open is null) —
    never just because a refresh saw it again; when a board was last read is `companies.last_checked_at`.
    `changed_at` moves on each of those writes, so `(changed_at, id)` is a reader's watermark.

    `data` is the normalised `Job` (`normalise.from_feed`) without its description, which is the
    `description` column, so the text is stored once (`crawler.snapshot.job_of` puts them together).
    `source_kind` is "ats" (an employer's board) or "feed" (a job API's harvest, M35). `title_vec`
    and `text_vec` are unit-length float16 embeddings, 384 dimensions in 768 bytes, filled by the
    crawler's embed pass (`crawler.embed`); `embed_model` says which model made them.
    """

    __tablename__ = "postings"
    __table_args__ = (
        UniqueConstraint("key", name="uq_postings_key"),
        # The matcher's first cut: open postings in a country, newest first.
        Index(
            "ix_postings_open_country",
            "country",
            "changed_at",
            postgresql_where=text(OPEN_POSTING_SQL),
            sqlite_where=text(OPEN_POSTING_SQL),
        ),
        # One board's postings, which a snapshot compares itself against.
        Index("ix_postings_board", "vendor", "board_token"),
        Index("ix_postings_changed", "changed_at", "id"),
        # The embed pass's queue: only the postings still without vectors, so finding them never scans
        # the corpus.
        Index(
            "ix_postings_unembedded",
            "id",
            postgresql_where=text(UNEMBEDDED_SQL),
            sqlite_where=text(UNEMBEDDED_SQL),
        ),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(512))
    source_kind: Mapped[str] = mapped_column(String(8))
    vendor: Mapped[str] = mapped_column(String(32))
    board_token: Mapped[str | None] = mapped_column(String(128))
    external_id: Mapped[str | None] = mapped_column(String(256))
    title: Mapped[str] = mapped_column(_Text)
    title_norm: Mapped[str] = mapped_column(_Text)
    company: Mapped[str] = mapped_column(_Text)
    country: Mapped[str | None] = mapped_column(String(2))  # ISO 3166-1 alpha-2, as `Location.country`
    city: Mapped[str | None] = mapped_column(_Text)
    remote: Mapped[str | None] = mapped_column(String(8))
    posted_at: Mapped[str | None] = mapped_column(Iso)
    closes_at: Mapped[str | None] = mapped_column(Iso)
    first_seen: Mapped[str] = mapped_column(Iso)
    changed_at: Mapped[str] = mapped_column(Iso)
    closed_at: Mapped[str | None] = mapped_column(Iso)
    content_hash: Mapped[str] = mapped_column(String(32))
    description: Mapped[str | None] = mapped_column(_Text)
    data: Mapped[dict[str, Any]]
    title_vec: Mapped[bytes | None] = mapped_column(LargeBinary)
    text_vec: Mapped[bytes | None] = mapped_column(LargeBinary)
    embed_model: Mapped[str | None] = mapped_column(String(128))


class MatchQueueRow(Base):
    """M34 (9 Dec): one account's place in the matcher's work queue (`match.queue`). Migration 0030.

    Global, like `companies`: `wera worker` claims accounts across every account, with `SELECT … FOR
    UPDATE SKIP LOCKED`, and the lease (`lease_until`) keeps one to its worker. `due_at` is when it is
    next matched; `scheduled` says the morning's watchlist pass asked for it, which runs as a watchlist
    run (an `intake_runs` row, the organisations, discovery) rather than a quiet pass between.

    `watermark_at`/`watermark_id` are the account's place in the corpus: the last `(changed_at, id)` its
    matches were stored up to. A pass reads only the postings past it and moves it on only after what it
    found is saved. A change to the profile's titles or places re-matches from the start. `matched_at` is
    when a worker last had it, whatever came of it.
    """

    __tablename__ = "match_queue"
    account: Mapped[str] = mapped_column(String(64), primary_key=True)
    due_at: Mapped[str] = mapped_column(Iso, index=True)
    lease_until: Mapped[str | None] = mapped_column(Iso)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(300))
    scheduled: Mapped[bool] = mapped_column(Boolean, default=False)
    watermark_at: Mapped[str | None] = mapped_column(Iso)
    watermark_id: Mapped[int | None] = mapped_column(Integer)
    matched_at: Mapped[str | None] = mapped_column(Iso)


class AdminAuditRow(Base):
    """15 Dec (M42, migration 0031): one admin action — clearing jobs, a role granted or revoked, an
    account's budget changed. Global, like `companies`: written by the admin routes and the start-up role
    sync, read by `/admin`. `actor` is the account (or `system` for the start-up sync); `detail` holds
    counts and before/after values, never a CV or a letter."""

    __tablename__ = "admin_audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[str] = mapped_column(Iso, index=True)
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str | None] = mapped_column(String(320))
    detail: Mapped[dict[str, Any]]


class AccountWatchRow(Base):
    """ATS-05 (30 Nov): one account's watch on one shared board. Migration 0021.

    Adding a watch never touches another account's. `pinned` keeps the board whatever discovery
    does; `source` says how it came to this account (discovery, match, manual, import).
    """

    __tablename__ = "account_watches"
    # 20 Dec (0037): the foreign key's columns indexed, as Supabase's advisor asked.
    __table_args__ = (
        ForeignKeyConstraint(["vendor", "token"], ["companies.vendor", "companies.token"], ondelete="CASCADE"),
        Index("ix_account_watches_vendor_token", "vendor", "token"),
    )
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_owner)
    vendor: Mapped[str] = mapped_column(String(16), primary_key=True)
    token: Mapped[str] = mapped_column(String(128), primary_key=True)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    added_on: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(16))


class JobPreferencesRow(Base):
    """PRF-07 (1 Dec): the account's answers to the Job Type QA, as `JobPreferences`. Migration 0023.

    One row per account, absent until the person answers; skipping the QA saves nothing.
    """

    __tablename__ = "job_preferences"
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_owner)
    data: Mapped[dict[str, Any]]
    updated_at: Mapped[str] = mapped_column(Iso)


class MasterLetterRow(Base):
    """6 Dec: the account's master cover letter, as `MasterLetter`. Migration 0027.

    One row per account, absent until the person saves one: the letter is optional, and with no
    row every pack's letter is written the way it was before (`nodes.tailor.write_letter`).
    """

    __tablename__ = "master_letter"
    user_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_owner)
    data: Mapped[dict[str, Any]]
    saved_at: Mapped[str] = mapped_column(Iso)


class JobRunRow(Base):
    """15 Dec (M44, migration 0032): one run of one scheduled job, from the wrapper every job in `wera
    scheduler` goes through (`services.job_runs`). Global, like `companies`: `account` is set for the
    per-account passes (the daily intake, each scheduled search) and null for a platform job.

    `status` is ok, failed, skipped (nothing to do, an account's channel off, a run already going) or
    missed (the watchdog's record of a slot that never ran). `detail` holds counts, never a CV."""

    __tablename__ = "job_runs"
    __table_args__ = (Index("ix_job_runs_job_started", "job", "started_at"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job: Mapped[str] = mapped_column(String(120))
    account: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[str] = mapped_column(Iso)
    finished_at: Mapped[str | None] = mapped_column(Iso)
    status: Mapped[str] = mapped_column(String(16))
    error: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)


class FeedbackRow(Base):
    """15 Dec (M46, migration 0034): what a person wrote with the app's Feedback button. Global, like
    `job_runs`, so `/admin` reads every account's without leaving the account scope; `account` names the
    writer, which is what puts these rows in an erase and an export (`services.erase.ACCOUNT_COLUMN`).
    `page` is the path the button was pressed on (no query); `rating` is 1–5 or null."""

    __tablename__ = "feedback"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[str] = mapped_column(Iso, index=True)
    account: Mapped[str] = mapped_column(String(64), index=True)
    page: Mapped[str | None] = mapped_column(String(200))
    rating: Mapped[int | None] = mapped_column(Integer)
    message: Mapped[str] = mapped_column(Text)

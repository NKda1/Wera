-- WERA: the Postgres schema, for Supabase.
--
-- Generated from services/agent/wera_agent/db/models.py by `uv run wera supabase`.
-- Do not edit: run the command again instead, and `uv run wera supabase --check` in CI.
--
-- To apply: paste into the Supabase SQL editor, or
--   psql "$SUPABASE_DB_URL" -f supabase/schema.sql
--
-- The agent must connect as the service role (or any role that bypasses RLS). The publishable
-- key cannot read these tables by design -- see the note on row-level security below.

create extension if not exists vector;

CREATE TABLE IF NOT EXISTS admin_audit (
	id SERIAL NOT NULL,
	at VARCHAR(32) NOT NULL,
	actor VARCHAR(64) NOT NULL,
	action VARCHAR(64) NOT NULL,
	target VARCHAR(320),
	detail JSONB NOT NULL,
	PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_admin_audit_at ON admin_audit (at);

CREATE TABLE IF NOT EXISTS companies (
	vendor VARCHAR(16) NOT NULL,
	token VARCHAR(128) NOT NULL,
	name TEXT NOT NULL,
	industry_code VARCHAR(1),
	industry_label VARCHAR(120),
	role_families JSONB NOT NULL,
	countries JSONB NOT NULL,
	matched_title TEXT,
	discovered_on DATE,
	source VARCHAR(16) NOT NULL,
	enabled BOOLEAN NOT NULL,
	terms_reviewed_on DATE,
	last_checked_at VARCHAR(32),
	last_status VARCHAR(32),
	last_job_count INTEGER,
	consecutive_failures INTEGER NOT NULL,
	next_due_at VARCHAR(32),
	lease_until VARCHAR(32),
	etag VARCHAR(256),
	last_modified VARCHAR(64),
	body_hash VARCHAR(32),
	change_rate FLOAT,
	last_changed_at VARCHAR(32),
	PRIMARY KEY (vendor, token)
);
CREATE INDEX IF NOT EXISTS ix_companies_industry_code ON companies (industry_code);
CREATE INDEX IF NOT EXISTS ix_companies_next_due_at ON companies (next_due_at);

CREATE TABLE IF NOT EXISTS contact (
	user_id VARCHAR(64) NOT NULL,
	email VARCHAR(320) NOT NULL,
	phone VARCHAR(64),
	address TEXT,
	PRIMARY KEY (user_id)
);

CREATE TABLE IF NOT EXISTS crawl_cache (
	key VARCHAR(80) NOT NULL,
	kind VARCHAR(16) NOT NULL,
	payload JSONB NOT NULL,
	stored_at VARCHAR(32) NOT NULL,
	expires_at VARCHAR(32) NOT NULL,
	PRIMARY KEY (key)
);
CREATE INDEX IF NOT EXISTS ix_crawl_cache_expires_at ON crawl_cache (expires_at);
CREATE INDEX IF NOT EXISTS ix_crawl_cache_kind ON crawl_cache (kind);

CREATE TABLE IF NOT EXISTS decisions (
	id SERIAL NOT NULL,
	user_id VARCHAR(64) NOT NULL,
	job_id VARCHAR(64) NOT NULL,
	gate INTEGER NOT NULL,
	decision VARCHAR(32) NOT NULL,
	note TEXT,
	decided_at VARCHAR(32) NOT NULL,
	reason_code VARCHAR(32),
	cv_version INTEGER,
	fit_total FLOAT,
	features JSONB,
	posting_id INTEGER,
	ad TEXT,
	PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_decisions_job_id ON decisions (job_id);
CREATE INDEX IF NOT EXISTS ix_decisions_user_id ON decisions (user_id);

CREATE TABLE IF NOT EXISTS feedback (
	id SERIAL NOT NULL,
	at VARCHAR(32) NOT NULL,
	account VARCHAR(64) NOT NULL,
	page VARCHAR(200),
	rating INTEGER,
	message TEXT NOT NULL,
	PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_feedback_account ON feedback (account);
CREATE INDEX IF NOT EXISTS ix_feedback_at ON feedback (at);

CREATE TABLE IF NOT EXISTS intake_runs (
	id VARCHAR(64) NOT NULL,
	user_id VARCHAR(64) NOT NULL,
	channel VARCHAR(32) NOT NULL,
	status VARCHAR(16) NOT NULL,
	started_at VARCHAR(32) NOT NULL,
	finished_at VARCHAR(32),
	progress FLOAT NOT NULL,
	phase VARCHAR(16) NOT NULL,
	detail VARCHAR(200),
	done INTEGER NOT NULL,
	total INTEGER NOT NULL,
	queries INTEGER NOT NULL,
	results INTEGER NOT NULL,
	new_jobs INTEGER NOT NULL,
	credits_used INTEGER NOT NULL,
	credits_saved INTEGER NOT NULL,
	local_pages INTEGER NOT NULL,
	fallback_pages INTEGER NOT NULL,
	queued INTEGER NOT NULL,
	errors JSONB NOT NULL,
	duration_ms INTEGER NOT NULL,
	settled BOOLEAN NOT NULL,
	stage_progress FLOAT NOT NULL,
	log JSONB NOT NULL,
	refusals JSONB NOT NULL,
	PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_intake_runs_status ON intake_runs (status);
CREATE INDEX IF NOT EXISTS ix_intake_runs_user_id ON intake_runs (user_id);

CREATE TABLE IF NOT EXISTS job_preferences (
	user_id VARCHAR(64) NOT NULL,
	data JSONB NOT NULL,
	updated_at VARCHAR(32) NOT NULL,
	PRIMARY KEY (user_id)
);

CREATE TABLE IF NOT EXISTS job_runs (
	id SERIAL NOT NULL,
	job VARCHAR(120) NOT NULL,
	account VARCHAR(64),
	started_at VARCHAR(32) NOT NULL,
	finished_at VARCHAR(32),
	status VARCHAR(16) NOT NULL,
	error TEXT,
	detail JSONB NOT NULL,
	PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_job_runs_job_started ON job_runs (job, started_at);

CREATE TABLE IF NOT EXISTS job_signals (
	user_id VARCHAR(64) NOT NULL,
	key VARCHAR(64) NOT NULL,
	url TEXT,
	job_id VARCHAR(64),
	title TEXT NOT NULL,
	company TEXT NOT NULL,
	source VARCHAR(16) NOT NULL,
	similarity FLOAT,
	keywords JSONB NOT NULL,
	education JSONB,
	job_hash VARCHAR(32),
	seen_at VARCHAR(32) NOT NULL,
	PRIMARY KEY (user_id, key)
);
CREATE INDEX IF NOT EXISTS ix_job_signals_job_id ON job_signals (job_id);
CREATE INDEX IF NOT EXISTS ix_job_signals_seen_at ON job_signals (seen_at);

CREATE TABLE IF NOT EXISTS jobs (
	user_id VARCHAR(64) NOT NULL,
	id VARCHAR(64) NOT NULL,
	dedupe_key VARCHAR(512) NOT NULL,
	status VARCHAR(32) NOT NULL,
	title TEXT NOT NULL,
	company TEXT NOT NULL,
	posted_at VARCHAR(32),
	first_seen VARCHAR(32) NOT NULL,
	snoozed_until VARCHAR(32),
	data JSONB NOT NULL,
	questions JSONB NOT NULL,
	posting_id INTEGER,
	PRIMARY KEY (user_id, id),
	UNIQUE (user_id, dedupe_key)
);
CREATE INDEX IF NOT EXISTS ix_jobs_hidden_near ON jobs (user_id, first_seen) WHERE status = 'hidden' AND coalesce(data ->> 'hiddenReason', '') LIKE '%Close to your titles, but not one of them%';
CREATE INDEX IF NOT EXISTS ix_jobs_posting_id ON jobs (posting_id);
CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs (status);
CREATE INDEX IF NOT EXISTS ix_jobs_user_status_seen ON jobs (user_id, status, first_seen);

CREATE TABLE IF NOT EXISTS kv (
	user_id VARCHAR(64) NOT NULL,
	key VARCHAR(64) NOT NULL,
	value JSONB NOT NULL,
	PRIMARY KEY (user_id, key)
);

CREATE TABLE IF NOT EXISTS llm_calls (
	id SERIAL NOT NULL,
	user_id VARCHAR(64) NOT NULL,
	task VARCHAR(32) NOT NULL,
	tier VARCHAR(16) NOT NULL,
	model VARCHAR(128) NOT NULL,
	input_tokens INTEGER NOT NULL,
	output_tokens INTEGER NOT NULL,
	cost_usd FLOAT NOT NULL,
	latency_ms INTEGER NOT NULL,
	ok BOOLEAN NOT NULL,
	code VARCHAR(32),
	detail VARCHAR(300),
	attempt INTEGER NOT NULL,
	called_at VARCHAR(32) NOT NULL,
	trace_id VARCHAR(32),
	cached_tokens INTEGER,
	reasoning_tokens INTEGER,
	PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_llm_calls_called_at ON llm_calls (called_at);
CREATE INDEX IF NOT EXISTS ix_llm_calls_task ON llm_calls (task);
CREATE INDEX IF NOT EXISTS ix_llm_calls_trace_id ON llm_calls (trace_id);
CREATE INDEX IF NOT EXISTS ix_llm_calls_user_id ON llm_calls (user_id);

CREATE TABLE IF NOT EXISTS master_cv (
	user_id VARCHAR(64) NOT NULL,
	version INTEGER NOT NULL,
	data JSONB NOT NULL,
	saved_at VARCHAR(32) NOT NULL,
	PRIMARY KEY (user_id, version)
);

CREATE TABLE IF NOT EXISTS master_letter (
	user_id VARCHAR(64) NOT NULL,
	data JSONB NOT NULL,
	saved_at VARCHAR(32) NOT NULL,
	PRIMARY KEY (user_id)
);

CREATE TABLE IF NOT EXISTS match_queue (
	account VARCHAR(64) NOT NULL,
	due_at VARCHAR(32) NOT NULL,
	lease_until VARCHAR(32),
	attempts INTEGER NOT NULL,
	last_error VARCHAR(300),
	scheduled BOOLEAN NOT NULL,
	watermark_at VARCHAR(32),
	watermark_id INTEGER,
	matched_at VARCHAR(32),
	PRIMARY KEY (account)
);
CREATE INDEX IF NOT EXISTS ix_match_queue_due_at ON match_queue (due_at);

CREATE TABLE IF NOT EXISTS postings (
	id SERIAL NOT NULL,
	key VARCHAR(512) NOT NULL,
	source_kind VARCHAR(8) NOT NULL,
	vendor VARCHAR(32) NOT NULL,
	board_token VARCHAR(128),
	external_id VARCHAR(256),
	title TEXT NOT NULL,
	title_norm TEXT NOT NULL,
	company TEXT NOT NULL,
	country VARCHAR(2),
	city TEXT,
	remote VARCHAR(8),
	posted_at VARCHAR(32),
	closes_at VARCHAR(32),
	first_seen VARCHAR(32) NOT NULL,
	changed_at VARCHAR(32) NOT NULL,
	closed_at VARCHAR(32),
	content_hash VARCHAR(32) NOT NULL,
	description TEXT,
	data JSONB NOT NULL,
	title_vec BYTEA,
	text_vec BYTEA,
	embed_model VARCHAR(128),
	PRIMARY KEY (id),
	CONSTRAINT uq_postings_key UNIQUE (key)
);
CREATE INDEX IF NOT EXISTS ix_postings_board ON postings (vendor, board_token);
CREATE INDEX IF NOT EXISTS ix_postings_changed ON postings (changed_at, id);
CREATE INDEX IF NOT EXISTS ix_postings_open_country ON postings (country, changed_at) WHERE closed_at IS NULL;
CREATE INDEX IF NOT EXISTS ix_postings_unembedded ON postings (id) WHERE text_vec IS NULL AND closed_at IS NULL;

CREATE TABLE IF NOT EXISTS provider_calls_daily (
	id SERIAL NOT NULL,
	day VARCHAR(10) NOT NULL,
	provider VARCHAR(32) NOT NULL,
	account VARCHAR(64),
	calls INTEGER NOT NULL,
	refusals INTEGER NOT NULL,
	failures INTEGER DEFAULT '0' NOT NULL,
	rate_limited INTEGER DEFAULT '0' NOT NULL,
	latency_ms_sum INTEGER DEFAULT '0' NOT NULL,
	breaker_trips INTEGER DEFAULT '0' NOT NULL,
	PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_provider_calls_daily_account ON provider_calls_daily (account);
CREATE INDEX IF NOT EXISTS ix_provider_calls_daily_day ON provider_calls_daily (day);
CREATE INDEX IF NOT EXISTS ix_provider_calls_daily_provider ON provider_calls_daily (provider);
CREATE UNIQUE INDEX IF NOT EXISTS uq_provider_calls_daily_key ON provider_calls_daily (day, provider, coalesce(account, ''));

CREATE TABLE IF NOT EXISTS search_profile (
	user_id VARCHAR(64) NOT NULL,
	data JSONB NOT NULL,
	PRIMARY KEY (user_id)
);

CREATE TABLE IF NOT EXISTS settings (
	user_id VARCHAR(64) NOT NULL,
	data JSONB NOT NULL,
	PRIMARY KEY (user_id)
);

CREATE TABLE IF NOT EXISTS skill_notes (
	user_id VARCHAR(64) NOT NULL,
	term VARCHAR(200) NOT NULL,
	cv_version INTEGER NOT NULL,
	kind VARCHAR(16) NOT NULL,
	same_as VARCHAR(200),
	evidence TEXT,
	family_note TEXT,
	model VARCHAR(128) NOT NULL,
	created_at VARCHAR(32) NOT NULL,
	PRIMARY KEY (user_id, term, cv_version)
);
CREATE INDEX IF NOT EXISTS ix_skill_notes_created_at ON skill_notes (created_at);

CREATE TABLE IF NOT EXISTS users (
	id VARCHAR(64) NOT NULL,
	email VARCHAR(320),
	is_admin BOOLEAN NOT NULL,
	created_at VARCHAR(32) NOT NULL,
	role VARCHAR(16) NOT NULL,
	email_verified BOOLEAN NOT NULL,
	plan VARCHAR(32) NOT NULL,
	plan_changed_at VARCHAR(32),
	PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS account_watches (
	user_id VARCHAR(64) NOT NULL,
	vendor VARCHAR(16) NOT NULL,
	token VARCHAR(128) NOT NULL,
	pinned BOOLEAN NOT NULL,
	added_on DATE NOT NULL,
	source VARCHAR(16) NOT NULL,
	PRIMARY KEY (user_id, vendor, token),
	FOREIGN KEY(vendor, token) REFERENCES companies (vendor, token) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_account_watches_vendor_token ON account_watches (vendor, token);

CREATE TABLE IF NOT EXISTS applications (
	id VARCHAR(80) NOT NULL,
	user_id VARCHAR(64) NOT NULL,
	job_id VARCHAR(64) NOT NULL,
	status VARCHAR(32) NOT NULL,
	created_at VARCHAR(32) NOT NULL,
	draft_started_at VARCHAR(32),
	draft_step VARCHAR(16),
	change_note TEXT,
	approved_at VARCHAR(32),
	submitted_at VARCHAR(32),
	follow_up_at VARCHAR(32),
	interview_at VARCHAR(32),
	notes TEXT,
	PRIMARY KEY (id),
	FOREIGN KEY(user_id, job_id) REFERENCES jobs (user_id, id)
);
CREATE INDEX IF NOT EXISTS ix_applications_job_id ON applications (job_id);
CREATE INDEX IF NOT EXISTS ix_applications_status ON applications (status);
CREATE INDEX IF NOT EXISTS ix_applications_user_id ON applications (user_id);
CREATE INDEX IF NOT EXISTS ix_applications_user_job ON applications (user_id, job_id);

CREATE TABLE IF NOT EXISTS fit_reports (
	user_id VARCHAR(64) NOT NULL,
	job_id VARCHAR(64) NOT NULL,
	evidence JSONB NOT NULL,
	model VARCHAR(128) NOT NULL,
	cv_version INTEGER,
	cv_hash VARCHAR(32),
	job_hash VARCHAR(32),
	created_at VARCHAR(32) NOT NULL,
	PRIMARY KEY (user_id, job_id),
	FOREIGN KEY(user_id, job_id) REFERENCES jobs (user_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS documents (
	id SERIAL NOT NULL,
	user_id VARCHAR(64) NOT NULL,
	application_id VARCHAR(80) NOT NULL,
	kind VARCHAR(16) NOT NULL,
	version INTEGER NOT NULL,
	content JSONB NOT NULL,
	created_at VARCHAR(32) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (application_id, kind, version),
	FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_documents_application_id ON documents (application_id);
CREATE INDEX IF NOT EXISTS ix_documents_user_id ON documents (user_id);

-- ---------------------------------------------------------------------------
-- MATCH-05: the embedding pre-filter.
--
-- Kept beside the job rather than inside `jobs.data`, because a vector column is a column.
-- `job_hash` is why a stored embedding can be trusted: a description that changed is a
-- different job, exactly as it is for the fit cache (COST-04).

create table if not exists job_embeddings (
    user_id     varchar(64) not null,
    job_id      varchar(64) not null,
    embedding   vector(384) not null,
    model       varchar(128) not null,
    job_hash    varchar(32),
    created_at  varchar(32) not null,
    primary key (user_id, job_id),
    foreign key (user_id, job_id) references jobs (user_id, id) on delete cascade
);

-- Cosine distance, which is what `prefilter.cosine` computes in Python today. `lists` suits a
-- few thousand rows; raise it if a watchlist ever grows past ~100k postings.
create index if not exists job_embeddings_vector
    on job_embeddings using ivfflat (embedding vector_cosine_ops) with (lists = 100);

-- ---------------------------------------------------------------------------
-- Row-level security.
--
-- Supabase exposes every table in `public` over PostgREST, and the publishable (anon) key is in
-- the web app's bundle, so an exposed table is a public table. Each of these holds something
-- personal: the CV and contact details, which jobs someone looked at, what they were written.
--
-- RLS is enabled with NO policies, so `anon` and `authenticated` can read and write nothing.
-- The agent connects with the service role, which bypasses RLS. When WERA becomes multi-user
-- (ARCHITECTURE §5, phase 3), add `user_id uuid references auth.users` to each table and a
-- policy per table -- do not relax this in the meantime.
alter table admin_audit enable row level security;
alter table companies enable row level security;
alter table contact enable row level security;
alter table crawl_cache enable row level security;
alter table decisions enable row level security;
alter table feedback enable row level security;
alter table intake_runs enable row level security;
alter table job_preferences enable row level security;
alter table job_runs enable row level security;
alter table job_signals enable row level security;
alter table jobs enable row level security;
alter table kv enable row level security;
alter table llm_calls enable row level security;
alter table master_cv enable row level security;
alter table master_letter enable row level security;
alter table match_queue enable row level security;
alter table postings enable row level security;
alter table provider_calls_daily enable row level security;
alter table search_profile enable row level security;
alter table settings enable row level security;
alter table skill_notes enable row level security;
alter table users enable row level security;
alter table account_watches enable row level security;
alter table applications enable row level security;
alter table fit_reports enable row level security;
alter table documents enable row level security;
alter table job_embeddings enable row level security;

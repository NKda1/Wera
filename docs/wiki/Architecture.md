# Architecture

WERA is two programs and a few shared services. The Next.js web app is a thin backend-for-frontend (BFF); the Python agent owns all the data and all the logic. This page says what runs, how the parts talk, and how accounts are kept apart.

```
Browser → Next.js route handlers (BFF) → FastAPI agent → LangGraph / services → gateway → OpenRouter
                                                      ↘ Postgres (Supabase) · Redis (Upstash) · providers
```

## Components

| Component | Where | What it does |
|---|---|---|
| Web app | `apps/web/` | App Router screens (Jobs, Review, CV, Upskills, Tracker, Settings, Onboarding, sign-in). Route handlers under `app/api/` forward to the agent and hold no business logic and no provider keys. Renders the cover letter PDF and both Word files (`@react-pdf/renderer`, `docx`). |
| Agent API | `services/agent/wera_agent/main.py`, `api/routes.py` | FastAPI on `127.0.0.1:8787`, started by `wera serve` (uvicorn). Answers only requests carrying `AGENT_TOKEN`. Runs searches, drafts packs, renders the CV PDF (RenderCV). |
| API workers | `AGENT_WORKERS` uvicorn processes | 1 under `pnpm dev`, 2 in the container, so a page load doesn't queue behind a search. Each has its own DB pool, Redis client and (after its first search) the embedding model (~150 MB). |
| Scheduler | `wera scheduler` → `api/scheduler.py:run_process` | The only process that runs scheduled jobs (`WERA_SCHEDULER=external`). Matches its jobs to every account's saved settings once a minute (`reconcile`). |
| Crawler | `wera crawler` → `wera_agent/crawler/run.py` | M32. Keeps the shared `postings` corpus filled from every known ATS board: claims due boards from Postgres (`FOR UPDATE SKIP LOCKED`), fetches them paced by a Redis token bucket per host, writes only what changed, and embeds new postings in a loop beside it. Off unless `crawler.enabled`; in the container, started when `WERA_CRAWLER=1` (with `--force`, so the variable is the deployment's switch). |
| Matcher workers | `wera worker` → `wera_agent/match/worker.py` | M34. Threads (`matcher.workers`, 4) that claim accounts from `match_queue` and run their watchlist pass from the corpus (`matcher.mode: corpus`). In the container, started when `WERA_MATCHER=1`. Nothing is queued while every account is in `legacy`, the default. |
| Postgres | Supabase (app), local Postgres 17 (telemetry, demo, tests) | App rows and LangGraph's checkpoint tables in one database. SQLite only under the unit tests. |
| Redis | Local Redis or Upstash (`REDIS_URL`) | The search queue and pool, shared provider answers, locks, breakers, meters, board cache, embedding cache. See [Caching and limits](Caching-and-limits.md). |
| OpenRouter | through `wera_agent/llm/gateway.py` | Every model call, via LangChain `ChatOpenAI` with `data_collection: deny`. |
| Logfire | both services | Traces and logs from `wera-agent` and `wera-web`; one click is one trace across both. OpenRouter broadcasts its own record of each call into the same project. See [Telemetry](Telemetry.md). |
| Supabase Auth | hosted mode only | Sign-in. The web app's Supabase client signs people in and reads nothing else. |

Other outside services: Serper and Firecrawl (search), the job APIs and ATS boards ([Sources](Sources.md)), IMAP for the alert inbox, Resend for the new-jobs digest.

## Processes and how they talk

```mermaid
flowchart LR
    B[Browser] -->|"cookies (Supabase session, hosted)"| W

    subgraph WEB["Next.js web app :3000"]
        W["proxy.ts<br/>session refresh"] --> RH["app/api route handlers (BFF)"]
        RH --> AC["lib/server/agent.ts<br/>the only agent client"]
    end

    AC -->|"HTTP on loopback<br/>Authorization: Bearer AGENT_TOKEN<br/>x-wera-user, x-wera-email"| API

    subgraph AGENT["Agent (services/agent)"]
        API["FastAPI workers ×AGENT_WORKERS<br/>token check → acting_for(account)"]
        BG["background tasks + thread pools<br/>intake runs, pack drafting, scoring"]
        SCH["wera scheduler<br/>APScheduler, reconcile every 60 s"]
        CR["wera crawler<br/>(WERA_CRAWLER=1)"]
        WK["wera worker<br/>(WERA_MATCHER=1)"]
        API --> BG
    end

    CR -->|"postings, board health"| PG
    CR -->|"token buckets"| R
    CR --> ATS["ATS boards"]
    SCH -->|"queue corpus-mode accounts"| PG
    WK -->|"claim match_queue, read postings"| PG

    API --> PG[("Postgres<br/>Supabase: app rows + LangGraph checkpoints")]
    BG --> PG
    SCH --> PG
    BG --> R[("Redis / Upstash")]
    SCH --> R
    BG --> GW["llm/gateway.py structured()"]
    GW --> OR["OpenRouter"]
    BG --> P["Serper · Firecrawl · job APIs<br/>ATS boards · IMAP · Resend"]
    API -.-> LF["Logfire"]
    W -.-> LF
    OR -.->|broadcast| LF
    LF -.->|"wera telemetry archive"| TPG[("local Postgres<br/>telemetry.records")]
```

### Web → agent

- `apps/web/lib/server/agent.ts` is the one client. Every call carries `Authorization: Bearer <AGENT_TOKEN>`. In hosted mode it also sends `x-wera-user` (the Supabase user id, verified with `getClaims` in `lib/server/account.ts`) and `x-wera-email`.
- Calls time out at 30 s, except a few routes where a person waits on a model or a lookup (CV parse/import, company brief, reading a job, a decision, the Upskills summary), which get 330 s. The agent's own ceiling for one model task is 300 s (`gateway.TASK_DEADLINE_SECONDS`), so the agent gives up first and says why.
- Errors come back as `{error: {code, message, fields}}` and are passed through as the same code.

### The agent's door

`main.py:create_app` installs one middleware:

1. `/healthz` is open (it reports `demoMode` and `codeVersion`). Everything else needs the token, compared with `secrets.compare_digest`; otherwise `401 UNAUTHORIZED`.
2. Hosted (`WERA_HOSTED=true`), a request with no `x-wera-user` is refused (`401 NO_ACCOUNT`). Self-hosted, no header means the local account (`LOCAL = "local"`).
3. The named account is checked (`services/accounts.py:checked_account`) and the request runs inside `tenancy.acting_for(account)`.

The agent believes `x-wera-user` only because the request also carries the service token. The web app is the one place that checks who is signed in.

### Long work

Slow work doesn't run inside the request. `POST /intake/run` creates the `intake_runs` rows and returns their ids; the run itself is deferred to a background task in that worker (`Store.defer`), and the web app polls `GET /intake/runs/{id}`. A Gate 1 approval likewise returns once the decision is saved, and the pack is drafted afterwards.

A run's work lives in the process that started it. If that process dies, `wera prepare` (or a single-process start) marks the run `failed` with `INTERRUPTED` on the next start (`main.settle_orphaned_runs`), so the account can search again.

Inside a run, work fans out to thread pools: scoring (`scoring_workers`, 6), reading postings (`harvest.READERS`, 3), the hunter (`hunt.workers`, 4), letter paragraphs (`letters.workers`, 4), near-miss keyword reads (`upskills.near_miss_workers`, 6). A pool thread starts with an empty context, so every pool that does account work wraps its function in `tenancy.carried`, which hands over the caller's account. Without it, work silently ran as `local` (fixed 2 Dec, SPEC 3.46).

### The scheduler

`api/scheduler.py`. Every trigger names its zone (15 Dec, M44): **UTC** unless marked "local", which is `scheduler.timezone` in `config/wera.yaml` (default Europe/London), used for the daily intake and each scheduled search.

| Job | When | Runs for |
|---|---|---|
| `nightly-backup` | 03:00 UTC (and once at start-up if the last ok run is over a day old) | `pg_dump` of the app database (`db/backup.py`) |
| `telemetry-archive` | 03:15 UTC (and once at start-up if the last run is over a day old) | Logfire → `telemetry.records` |
| `provider-rollup` | 00:05 UTC (and the start-up catch-up) | Yesterday's Redis meters → `provider_calls_daily` |
| `reconcile-accounts` | every 60 s | Matches the jobs below to every account's settings, and the UTC switched jobs to `config/wera.yaml` (re-read when its mtime moves) |
| `scheduler-leader` | every 30 s | Renews the Redis leader lock; the holder writes the heartbeat |
| `scheduler-watchdog` | every 15 min | A job more than 2 h past its slot with no run: a `missed` row and an admin alert |
| `scheduled-search:<account>` | the account's own cron (`settings.searchSchedule`), local | A board search, then the new-jobs email if asked for |
| `morning-watchlist` | 06:30 local | The watchlist channel, for accounts with `scheduledIntake` on. An account in `corpus` mode is **queued** for `wera worker` (`match_queue`) instead of run here |
| `discovery-gaps` | 00:30 UTC, when `discovery.gaps.enabled` | Serper `site:` searches where demand outruns the corpus (M36) |
| `job-api-harvest` | 03:30 UTC, when `harvest.enabled` (and the start-up catch-up) | The job APIs read in bulk into the corpus (M35) |
| `job-api-prewarm` | 04:30 UTC, when `harvest.enabled` and `harvest.prewarm.enabled` | The most-asked job-API questions asked once each (M35) |
| `discovery-adopt` | 05:00 UTC, when `discovery.saved.enabled` | Boards named by every account's open jobs and the corpus's feed postings (M36) |
| `discovery-retag` | 05:30 UTC, when `discovery.retag.enabled` | Each board's role families and countries from its own postings (M36) |
| `inbox-check` | 07:00–22:00 local, every 3 h | The shared alerts mailbox, read **once** and each message routed by its plus-tag to that account's intake (`services/inbox_routing.py`); a mailbox that is `local`'s alone is read per account as before |
| `daily-recheck` | 07:20 local | The lifecycle sweep, same accounts |

The three daily intake jobs exist while any account has `scheduledIntake` on, and each skips accounts that don't (SCH-05: off by default). The UTC jobs are platform jobs (once for everyone) and are **off by default**: each is added only when its switch in `config/wera.yaml` is on. Board search never runs on its own unless the person schedules it, because it is the channel that spends credits. Nothing is scheduled in demo mode. The scheduler process also resumes pack drafts a dead process left half-done and runs the lifecycle sweep at start-up if it is due.

There is no direct channel between an API worker and the scheduler: a Settings save lands in the database, and the scheduler picks it up within a minute.

**Reliability (15 Dec, M44).**

- **One leader.** Each `wera scheduler` takes a Redis lock (`wera:scheduler:leader`, `SET NX PX`, 90 s, renewed every 30 s, `services/leader.py`). Only the holder runs jobs; a second scheduler (a laptop beside the container on one Supabase) logs that it waits and takes over within 90 s of the holder stopping. Without Redis every scheduler runs every job, as before.
- **`job_runs`.** Every job goes through one wrapper (`services/job_runs.py:tracked`) that writes a row (`ok`, `failed`, `skipped`, `missed`, with the error and counts in `detail`); the per-account passes add a row per account. An account whose channel is off is `skipped` (it used to raise `NO_CHANNELS` into a log); an account with a run already going is retried once after 10 min (`<job>:retry`), then `skipped`.
- **Alerts.** A failed job, or one the watchdog (or APScheduler's own misfire) finds missed, emails `ADMIN_EMAILS` and every admin account through Resend, at most once per job per 6 h.
- **Heartbeat.** `wera:scheduler:heartbeat` in Redis, written by the leader every 30 s and after each job; `GET /healthz?deep=1` reports it with the database and Redis, and answers 503 when any fails. Plain `/healthz` is unchanged.

## Accounts and row-level security

**One context variable decides whose data a piece of work touches** (`wera_agent/tenancy.py`). The session layer reads it, so no query has to be told:

- `db/session.py:ACCOUNT_OWNED` lists the per-account tables (`master_cv`, `contact`, `search_profile`, `settings`, `jobs`, `fit_reports`, `applications`, `documents`, `decisions`, `intake_runs`, `llm_calls`, `skill_notes`, `account_watches`, `job_preferences`, `job_signals`, `master_letter`). Each has a `user_id`.
- A `do_orm_execute` listener adds `user_id = <account>` to every ORM select, update and delete on those tables. A `before_flush` listener stamps new rows with the session's account.
- A statement that must see every account (the scheduler listing them, retirement checking every account's pins) opts out with `.execution_options(all_accounts=True)`. Nothing else does.
- `owned(session, Model, *key)` reads one row of an account-owned table for the current account.

Shared, global tables: `companies` (ATS boards), `postings` (the corpus, M32), `match_queue` (keyed by account, but global like `companies`, M34), `crawl_cache`, `kv` (keyed explicitly, including the platform's id counter under `PLATFORM = "_platform"`), `provider_calls_daily`, `users`.

**Row-level security** is on for every table in `public`, with no policy, and Supabase's API roles (`anon`, `authenticated`) have no grants (`migrate.secure_public_schema`, run by `wera prepare` on every start). The agent connects as the owner, which RLS doesn't restrict; the publishable key in the web bundle can read nothing through PostgREST. See [Database and migrations](Database-and-migrations.md#row-level-security).

**Admins** are the emails in `ADMIN_EMAILS` (claimed on first sign-in). Only an admin may clear jobs (`allow_clear_jobs`, off by default) or raise their own weekly model budget above the platform cap.

## Where the logic lives

| Folder | Holds |
|---|---|
| `wera_agent/api/` | HTTP routes and the scheduler |
| `wera_agent/graphs/` | `intake.py` (one run over channels), `search_pipeline.py` (board search), `application.py` (Gate 1 → pack → Gate 2), `recheck.py` (lifecycle sweep), `preview_reads.py` |
| `wera_agent/nodes/` | Steps that call a model or decide: `strategist`, `prefilter`, `fit`, `tailor`, `letter_plan`, `letter_adapt`, `guard`, `ats`, `ats_optimise`, `analyse`, `answers` |
| `wera_agent/sources/` | Everything that reaches outside: Serper, Firecrawl, job APIs (`feeds/`), ATS feeds, the hunter, the harvester, robots, the provider guard |
| `wera_agent/crawler/` | The corpus: `run` (the crawler loop), `schedule` (claiming and releasing boards), `ratelimit` (token buckets, vendor caps, AIMD), `snapshot` (what changed), `embed`, `harvest` (job APIs in bulk), `prewarm`, `net` |
| `wera_agent/match/` | The matcher: `percolate` (every account's targets against new postings at once), `run` (one account's pass), `queue`, `worker`, `compare` (recall against the per-account path) |
| `wera_agent/services/` | `store.py` (the database state machine behind the routes), companies, accounts, drafting, Upskills, email |
| `wera_agent/domain/` | Pure logic: filters, dedupe, scoring, places, vocab, the citation guard |
| `wera_agent/llm/` | `gateway.py`, prompts, demo responders, pricing |
| `wera_agent/schemas/` | Pydantic contracts. JSON Schema is exported to `packages/schemas/json/` and the TypeScript types in `apps/web/lib/contracts.gen.ts` are generated from it |

Pydantic is canonical: change a contract in Python, then run `uv run wera schemas` and `pnpm --filter web gen:contracts`. CI fails if either is stale.

## Processes added by the 10k-user plan

All three are built and **off by default**; the same image runs them, on the same Supabase and Upstash (no new infrastructure).

| Process | Switch | Status |
|---|---|---|
| `wera crawler` (M32) | `crawler.enabled`, or `WERA_CRAWLER=1` in the container | Fills the corpus. Board health is updated by its checks; nothing user-facing reads the corpus unless an account is in `corpus` mode |
| `wera worker` (M34) | `WERA_MATCHER=1` in the container; work exists only for accounts in `matcher.mode: corpus` | Runs corpus-mode accounts' watchlist passes. See [The watchlist](The-watchlist.md#matching-the-corpus-m34) |
| Harvest, pre-warm, discovery passes (M35, M36) | `harvest.enabled`, `discovery.<pass>.enabled` | Scheduled jobs in `wera scheduler` (table above); each also runs by hand (`wera harvest`, `wera prewarm`, `wera discover saved\|gaps\|commoncrawl`, `wera companies retag`) |

Still to come: **corpus-first search** (M35, behind `search.corpus_first`), where a board search reads the account's corpus matches before asking any provider, and the rest of the M37 clean-up (in progress: `wera jobs prune-hidden` and `wera jobs backfill-postings` are being added; the 07:20 sweep reading `postings.closed_at` is still to come). Not yet done either: releasing the database connection while a score waits on the model.

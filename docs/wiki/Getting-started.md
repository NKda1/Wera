# Getting started

How to run WERA on a laptop, in demo mode or against real providers, and how to run the tests.

## Prerequisites

| Tool | Version | Why |
|---|---|---|
| Node | 24 (CI); `package.json` allows ≥ 22 | The web app (Next.js 16) and `scripts/dev.mjs` |
| pnpm | 10.34.7, through `corepack` | Workspace installs (`packageManager` in `package.json`) |
| uv | any recent | The Python agent (Python 3.12, pinned in `uv.lock`) |
| Postgres 17 | Homebrew is what the owner uses | Demo data (`wera_demo`), the telemetry archive, the Postgres test lane, eval scratch databases |
| Redis | any; `brew install redis && brew services start redis` | The search queue, shared answers, meters, caches. Upstash in the hosted beta |
| `pg_dump` | comes with Postgres | Nightly backups (`wera db backup`) |

Optional: `uv sync --extra browser && uv run playwright install chromium` adds the headless-browser rung of the page reader (about 150 MB). Without it, pages that render only in JavaScript fall through to the fast model or a paid Firecrawl scrape. See [How a search works](How-a-search-works.md#stage-3-reading-a-posting).

## First run

```bash
corepack pnpm install
corepack pnpm dev
```

Open <http://localhost:3000>.

### What `pnpm dev` starts

`scripts/dev.mjs` does this, in order:

1. **Generates a random `AGENT_TOKEN`** (24 bytes, hex) unless one is already set, and gives it to both the agent and the web app. Only that web app can talk to that agent.
2. **`[prep]` `wera prepare`**, once: migrate the database with Alembic, seed an empty one, mark runs a dead process left `running` as failed (`INTERRUPTED`), and switch on row-level security on Postgres. If it fails, nothing else starts.
3. **`[agent]` `wera serve`**: the FastAPI agent on `127.0.0.1:8787`, one worker, **no auto-reload**.
4. **`[sched]` `wera scheduler`**: the schedule in its own process.
5. **`[web]` `next dev`**: the web app on `:3000`.

Steps 3 and 4 run with `WERA_PREPARED=1` (don't redo step 2) and `WERA_SCHEDULER=external` (only the scheduler process runs jobs). If any process exits, the others are stopped. Ctrl+C stops all of them.

The web process gets only the browser-safe variables from `.env.local`: the `NEXT_PUBLIC_*` keys, `WERA_HOSTED` and `WERA_PUBLIC_URL`. Provider keys stay with the agent.

> **After changing Python, restart `pnpm dev`.** The agent doesn't reload. In development the web app compares its fingerprint of `wera_agent/**/*.py` with the agent's (`GET /healthz` → `codeVersion`) and shows "The agent is running older code than the app" when they differ (SET-08).

## Demo mode versus live

| | Demo (`WERA_DEMO_MODE=true`, the default) | Live (`WERA_DEMO_MODE=false`) |
|---|---|---|
| Model calls | Deterministic responders in `wera_agent/llm/demo.py`, still validated against the real schemas | OpenRouter (or `LLM_BASE_URL`) |
| Network | Blocked (`wera_agent/http.py`); Redis is never contacted | Real providers |
| Database | `DEMO_DATABASE_URL`, default `postgresql://localhost/wera_demo` | `DATABASE_URL` |
| Data | A fictional CV, profile, jobs and packs from `fixtures/demo/` | Starts empty: a CV and profile are seeded to edit; jobs are never seeded |
| Scheduler | Off | On (each account's settings decide which jobs run) |

Demo mode needs a Postgres database to exist (the agent doesn't create one): `createdb wera_demo`. The Playwright end-to-end tests point it at a SQLite file instead.

**Demo mode is for running the UI, not for verifying behaviour.** The responders are written to exercise contracts and pass where a real model can fail. Check changes to scoring, letters or search against live providers, on an eval database (see [Evals](Evals.md)).

## `.env.local`

```bash
cp .env.example .env.local    # git-ignored; gitleaks blocks a key in a commit
```

Both processes read the repo-root `.env.local`: the agent through `wera_agent/settings.py` (the only Python module that reads secrets), the web app through `scripts/dev.mjs`. `.env.example` documents every name with comments; this table groups them. Names only. Never paste values into docs, issues or logs.

| Group | Variables | One line each |
|---|---|---|
| Models | `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_PROXY_URL` | OpenAI-compatible endpoint (OpenRouter by default); its key (set a per-key credit limit on it); an optional proxy in front |
| Search | `SERPER_API_KEY`, `FIRECRAWL_API_KEY` | Google searches for discovery; Firecrawl for board discovery, links renders and last-resort page reads |
| Job APIs | `REED_API_KEY`, `USAJOBS_API_KEY`, `USAJOBS_EMAIL`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `CAREERJET_API_KEY`, `CAREERJET_REFERER`, `RELIEFWEB_APPNAME`, `HIMALAYAS_API_KEY`, `JOOBLE_API_KEY` | One per API; each API is skipped while its key is unset. See [Sources](Sources.md) |
| Redis | `REDIS_URL` | Local `redis://127.0.0.1:6379/0`, or Upstash's `rediss://` URL |
| Alert inbox | `ALERTS_IMAP_HOST`, `ALERTS_IMAP_USER`, `ALERTS_IMAP_APP_PASSWORD`, `ALERTS_FOLDER` | A dedicated mailbox, read-only (`BODY.PEEK`) |
| Email out | `RESEND_API_KEY`, `EMAIL_FROM`, `EMAIL_LINK_SECRET` | The new-jobs digest after a scheduled search; the secret signs its one-click "off" link |
| Mode | `WERA_DEMO_MODE` | Demo (default `true`) or live |
| Databases | `DATABASE_URL`, `DEMO_DATABASE_URL`, `WERA_READONLY_URL`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | The app database; the demo's own; a SELECT-only role for viewers; pool size per worker |
| Telemetry | `LOGFIRE_ENABLED`, `LOGFIRE_TOKEN`, `LOGFIRE_READ_TOKEN`, `TELEMETRY_DATABASE_URL` | Tracing on/off; write token; project read token for the archive; where the archive goes |
| Server metrics | `POSTGRESQL_USERNAME`, `POSTGRESQL_PASSWORD`, `REDIS_MONITOR_USERNAME`, `REDIS_MONITOR_PASSWORD` | Logins for `scripts/otel-collector.sh` (a `pg_monitor` role, a Redis ACL user) |
| Process wiring | `AGENT_URL`, `AGENT_TOKEN`, `AGENT_PORT`, `AGENT_WORKERS` | Set by `pnpm dev` or the container; only set them by hand if you start the processes yourself |
| Hosted | `WERA_HOSTED`, `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`, `WERA_PUBLIC_URL`, `ADMIN_EMAILS`, `WERA_ADMIN_LOCAL_ACCOUNT` | Sign-in through Supabase; the public address sign-in links return to; admin emails (confirmed addresses only, revoked at the next start when removed; admin actions need two-step sign-in, see [Security and admin](Security-and-admin.md)); opt-in admin → local-account mapping |
| Front door (M42) | `NEXT_PUBLIC_TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` | Cloudflare Turnstile on Create account and the sign-in link (no check while either key is empty; the site key is public and a Docker build arg); the web app's request limits over Upstash REST (nothing is limited while empty) |
| Product analytics (M46) | `NEXT_PUBLIC_POSTHOG_KEY`, `NEXT_PUBLIC_POSTHOG_HOST`, `POSTHOG_PROJECT_KEY` | PostHog (an EU project): the project API key in both (public; it can only send events; a Docker build arg for the web app), the host left at `https://eu.i.posthog.com` (the CSP allows only that one). Hosted only; nothing is sent while the key is empty, and the agent sends nothing in demo mode. See [Telemetry](Telemetry.md#product-analytics-posthog-m46) |
| Container | `NGROK_AUTHTOKEN`, `NGROK_DOMAIN`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`, `WERA_CRAWLER`, `WERA_MATCHER` | ngrok in front of the web app (both needed); Upstash credentials if used; `1` starts the corpus crawler (`wera crawler --force`) or the matcher workers (`wera worker`) beside the scheduler, both off by default |

`WERA_PREPARED` and `WERA_SCHEDULER` are set by `pnpm dev` and `scripts/container-start.sh`; don't set them in `.env.local`.

## Databases on a laptop

| Database | Where | Holds |
|---|---|---|
| App data | **Supabase** (`DATABASE_URL`, the session pooler on port 5432) for the hosted beta; a local `wera` database for a self-hosted install | Everything the app reads and writes |
| `wera_demo` | Local Postgres | Demo mode's seeded data |
| `wera_test` | Local Postgres | The Postgres test lane, wiped per test |
| `wera_eval` (or `<db>_eval`) | Same server as `DATABASE_URL` | Eval scratch data, created on demand and wiped per run |
| Telemetry archive | Local Postgres (`TELEMETRY_DATABASE_URL`) | `telemetry.records`. Never written to the hosted app database |

Supabase's direct host is IPv6-only, so connect through the session pooler. A VPN or some managed Wi-Fi networks block the pooler's Postgres handshake; see [Runbooks](Runbooks.md#supabase-unreachable). If the database can't be reached, start-up fails within about 10 seconds with "Can't reach the database at …".

More: [Database and migrations](Database-and-migrations.md).

## Redis

Redis must answer before a live search spends anything: a search stops with `REDIS_DOWN` otherwise. Everything WERA keeps there is listed in [Caching and limits](Caching-and-limits.md#what-lives-in-redis). Tests use `fakeredis`; demo mode never connects.

## Running the tests

All commands from `services/agent/` unless noted.

```bash
# The agent suite on SQLite (a fresh file per test). Outbound network is blocked by pytest-socket.
uv run pytest -q

# The same suite on Postgres. Needs a role that may drop schemas (the per-test wipe does).
# Never point this at `wera` or Supabase.
WERA_TEST_DATABASE_URL=postgresql://<owner>@localhost:5432/wera_test uv run pytest -q

# Generated files that CI checks
uv run wera schemas --check      # packages/schemas/json matches the Pydantic models
uv run wera supabase --check     # supabase/schema.sql matches the SQLAlchemy models
uv run wera docs generate --check   # docs/wiki's CLI and config references match the parser and WeraConfig

# The golden eval on the demo responders (what CI runs; no network, no cost)
uv run wera eval --strict
```

From the repo root:

```bash
pnpm --filter web test          # vitest
pnpm typecheck                  # tsc --noEmit for the web app
pnpm --filter web check:contracts   # lib/contracts.gen.ts matches the JSON Schemas
pnpm --filter web test:e2e      # Playwright journeys in demo mode
pnpm test                       # web unit tests, then the agent suite
```

Before a milestone is signed off, the agent suite runs on both SQLite and Postgres. CI does the same (`.github/workflows/ci.yml`: jobs `secrets`, `web`, `agent`, `agent-postgres`, `e2e`), on fixtures only and with no repository secrets.

## Lint and format

```bash
cd services/agent
uv run ruff check .
uv run ruff format .            # CI runs `ruff format --check .`
```

The web app has no separate lint script; `pnpm typecheck` and the build are its checks. gitleaks runs before each commit once you install the hook (`uvx pre-commit install`) and over the full history in CI.

## Running the container

The `Dockerfile` builds one image: the web app on `:3000` (the only published port) and the agent on loopback, started by `scripts/container-start.sh` the same way `pnpm dev` does (prepare, scheduler, the crawler and matcher workers when `WERA_CRAWLER=1` / `WERA_MATCHER=1`, `AGENT_WORKERS` API workers, default 2, then the web app once `/healthz` answers, then ngrok if configured). Two build args are inlined into the web bundle and are public by design: `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`. Every secret is a runtime variable; see the "Container" section of `.env.example`.

## Next

- Set up for real use: import a CV on the CV screen, regenerate the profile from it on the Jobs screen, then press **Search now**.
- Read [Architecture](Architecture.md) before changing anything that crosses the web/agent boundary.

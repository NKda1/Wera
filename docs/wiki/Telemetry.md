# Telemetry

WERA sends traces, logs and metrics to Logfire, keeps them past Logfire's 30 days in a local Postgres archive, and keeps its own ledgers (`llm_calls`, `intake_runs`, `provider_calls_daily`) in the app database. Everything sent is metadata: no prompt or reply text, no CV or job text, no contact details, no keys.

Code: `wera_agent/observability.py`, `wera_agent/services/telemetry_archive.py`, `wera_agent/llm/gateway.py` (`_record`, `_publish`, `_openrouter_trace`), `apps/web/lib/server/telemetry.ts`, `scripts/otel-collector.sh`, `infra/otel/`.

## Logfire

| | Agent | Web |
|---|---|---|
| Service name | `wera-agent` | `wera-web` |
| Configured in | `wera_agent/observability.py` | `apps/web/lib/server/telemetry.ts` via `instrumentation.ts` |
| Token | `LOGFIRE_TOKEN`, else `.logfire/logfire_credentials.json` (from `logfire init`) | the same |

Nothing is sent without a token, whatever `LOGFIRE_ENABLED` says. The `environment` attribute is `demo`, `real`, or the run's label (`eval` for `wera eval`), so eval traffic is easy to filter. The web server propagates W3C trace context on its calls to the agent, so one click is one trace across both services.

What the agent traces:

| Span | Carries |
|---|---|
| FastAPI requests | Route, status, validation failure counts; no payload. Run-progress polls (`/intake/runs/{id}`) and `/healthz` are excluded with everything beneath them |
| HTTP (`instrument_httpx`) | Every provider, ATS feed and OpenRouter call; no headers or bodies, URLs cleaned of keys (Adzuna, Jooble) and the person's IP (Careerjet) |
| Database (`instrument_psycopg`) | One span per statement, never its parameters |
| Redis (`instrument_redis`) | The command name only |
| `llm {task}` | One per model task: `llm.model`, `llm.attempts`, `llm.ok`, `llm.input_tokens`, `llm.output_tokens`, `llm.latency_ms`, `llm.code`; each attempt's HTTP request is a child |
| `search pipeline` | A board search's counts: tiers, Serper queries, results, postings, hunter stats, reads by path, rejections, Firecrawl credits, surfaced, queued, why it was short, countries and sources that ran dry, previews |
| `feed {id}`, `embed n={n} cached={cached}`, `score batch n={n} workers={workers}`, `provider …` | One job-API call; one embedding batch with cache hits; one scoring batch; a Firecrawl SDK call (its HTTP isn't instrumented) |
| `scheduled search`, `database backup` | Scheduler work |

Model metrics (calls, cost, latency, tokens by task, tier and model) are exported too. Log records pass through the same redacting filter as the console.

## OpenRouter's own record (OBS-06)

`llm_calls` once said a week cost $0.33 when OpenRouter had billed $2.05 (15 Nov). Since then OpenRouter's **Broadcast** sends each call's own trace — tokens and cost as it billed them — to the same Logfire project through its OpenTelemetry destination, with Privacy Mode on. Each call carries a `trace` block (trace id, parent span id, task name, environment), so OpenRouter's record nests under that call's `llm {task}` span and joins to `llm_calls.trace_id`. Migration 0014's views `analytics.openrouter_calls` and `analytics.spend_reconciled` read it from the archive beside `llm_calls`.

When OpenRouter reports a call's cost in the reply, the gateway stores that figure in `llm_calls.cost_usd`; the price table in `config/wera.yaml` is only for calls it doesn't, and for the pre-flight budget estimate.

## The archive in Postgres (OBS-01)

Logfire keeps 30 days. `wera telemetry archive` copies everything into `telemetry.records` (keyed `(trace_id, span_id)`, attributes as `jsonb`) in the database `TELEMETRY_DATABASE_URL` names — a **local** Postgres. Hosted, it must be set: the archive never writes to the app's Supabase database.

```bash
cd services/agent
uv run wera telemetry archive              # since the watermark
uv run wera telemetry archive --since 7d   # re-read a window (Logfire keeps 30d)
uv run wera telemetry status               # how much is held, from when, by service, size
```

How it reads, and why:

- Through Logfire's query API with a **project read token** (`LOGFIRE_READ_TOKEN`; Logfire → project → Settings → Read tokens). The write token can't read, and an organisation API key is refused with 401.
- From a watermark in `telemetry.archive_state`, in windows of up to a day; a window that comes back full (10,000 rows) is halved and asked again, down to a second. The watermark moves after each window commits, so an interrupted archive resumes.
- **It stops 10 minutes before now** (`SETTLE`), so spans still arriving aren't missed, and **re-reads the hour behind the watermark** each run, because Logfire files a span under when it started but writes it when it ends. Inserts are `on conflict do nothing`, so overlaps are free.
- `pending_span` rows are skipped. Never in demo mode.
- Scheduled nightly at 03:15, and once more, a minute after the scheduler starts, when the last archive is over a day old (a laptop asleep for a week still archives that week).

## Server metrics

`scripts/otel-collector.sh` runs the OpenTelemetry Collector's `postgresql` and `redis` receivers (`infra/otel/postgresql.yaml`, `infra/otel/redis.yaml`) and sends them to Logfire as `service_name = 'postgresql'` and `'redis'`, logging in as `logfire_monitor` (`pg_monitor` only; a Redis ACL user allowed `INFO` and `CONFIG GET`). `scripts/otel-collector.sh install` keeps it running as a launchd agent on macOS.

It is sized for Logfire's bill, which counts each metric point as a record against the plan's monthly allowance: the Postgres config sends about 27 points a minute (~1.2M a month) and Redis is scraped every 5 minutes (~1.3M a month). Logfire's own templates would send millions a day.

## WERA's own ledgers

| Table or view | Holds |
|---|---|
| `llm_calls` | One row per model call attempt: task, tier, model, attempt, ok, code, tokens, cost, latency, `trace_id`. No text. The weekly budget and the daily scoring limit are counted from it |
| `intake_runs` | One row per channel run: status, phase, counts, credits used and saved, errors, refusals, and `log` (each finished step's `{at, phase, message, ms}`) |
| `provider_calls_daily`, view `provider_spend_daily` | Provider calls and refusals per account per day, with model spend beside them |
| `analytics.jobs`, `analytics.runs`, `analytics.funnel`, `analytics.spend_daily`, `analytics.model_calls`, `analytics.fit_totals` | Views over `public` with the JSON flattened (Postgres only, migration 0011); `fit_totals` is a table refreshed after each scoring pass (`wera analytics refresh`) |

## Useful queries

Run against a read-only connection (`WERA_READONLY_URL`). The `analytics` views and ledgers are in the app database; `telemetry.records` is in the telemetry database.

Model spend and failures by day:

```sql
select day, model_usd, model_calls, model_failures, firecrawl_credits, search_queries, runs
from analytics.spend_daily order by day desc limit 14;
```

Model latency by task this week:

```sql
select task, model, count(*) as calls,
       percentile_cont(0.5) within group (order by latency_ms) as p50_ms,
       percentile_cont(0.95) within group (order by latency_ms) as p95_ms,
       sum(cost_usd) as usd
from analytics.model_calls
where called_at > now() - interval '7 days'
group by 1, 2 order by usd desc;
```

Provider calls and refusals per day:

```sql
select day, provider, sum(calls) as calls, sum(refusals) as refusals
from provider_calls_daily group by 1, 2 order by 1 desc, 3 desc;
```

Where a watchlist pass spent its time (each step's line in the run log):

```sql
select r.id, r.started_at, e->>'phase' as phase, (e->>'ms')::int as ms, e->>'message' as message
from intake_runs r, jsonb_array_elements(r.log) e
where r.channel = 'watchlist'
order by r.started_at desc, ms desc limit 40;
```

Recent board searches, from the archive:

```sql
select start_timestamp, duration,
       attributes->>'serper_queries' as serper, attributes->>'read' as read,
       attributes->>'surfaced' as surfaced, attributes->>'short' as short
from telemetry.records
where span_name = 'search pipeline'
order by start_timestamp desc limit 20;
```

Embedding cache hit rate by day:

```sql
select date_trunc('day', start_timestamp) as day,
       sum((attributes->>'cached')::int) as cached, sum((attributes->>'n')::int) as texts
from telemetry.records
where span_name = 'embed n={n} cached={cached}'
group by 1 order by 1 desc;
```

Logfire stores a templated span's `span_name` as its template (`llm {task}`); the filled-in text is `message`.

## Dashboards

- **Logfire**: traces, the model metrics, and the Postgres and Redis server metrics, all in one project.
- **The run panel** on the Jobs screen and each run's `log`: what one run did and how long each step took.
- **Settings**: the week's model spend against the budget, Firecrawl credits this week, Google searches and lookups left today.
- **Grafana or Metabase** over `analytics.*` for standing dashboards, if wanted.
- **"WERA Scale Simulation"**: the M30 dashboard of the scale simulation's break points (see [Evals](Evals.md#the-scale-simulation)). M38 republishes it with before-and-after figures.

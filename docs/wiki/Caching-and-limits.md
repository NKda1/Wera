# Caching and limits

WERA calls paid and rate-limited providers on behalf of many people. Three rules hold everywhere on this page:

1. **A cached answer is free and never counted against a cap.** Caps exist to bound an invoice; free work doesn't belong in them. A cache changes how far a budget reaches, not the budget.
2. **A cache or Redis failure is never a run failure.** Every read and write swallows its own error; the worst a broken cache can do is make a search cost what it did without it. (The one exception: a search refuses to start with `REDIS_DOWN` if Redis doesn't answer at all, before anything is spent, because its queue lives there.)
3. **Limits refuse rather than overspend**, and say which limit stopped the work.

## The provider guard

`wera_agent/sources/provider_guard.py` (SPEC SRCH-33). Every Serper query, every job-API call and (since M31) every Firecrawl spend goes through a `Guard(redis, provider)`. It keeps four things per provider in the Redis every process shares. Providers: `serper`, `firecrawl`, `reed`, `usajobs`, `reliefweb`, `himalayas`, `arbeitnow`, `adzuna`, `careerjet`, `jooble` (`PROVIDERS`). ATS vendors get guards named `ats-<vendor>` for their breaker.

### 1. Shared answers

`Guard.shared(key, fetch)`: the answer to a query, kept for `guard.cache_minutes` (180) or the provider's own `cache_minutes_by` (Serper 360 minutes, every job API 1,440), **keyed on the query alone** — no person, no plan — so two hundred people asking the same question make one call.

The key is `answer_key(provider, *parts)`: a SHA-256 of the provider and the request parts after `canonical_query` (M31), which casefolds and collapses whitespace at any depth, so "Graduate Software Engineer" and "graduate  software engineer" share an answer. Only the key is folded; the request goes out as written. A secret is never part of a key (Jooble's key is in its URL path and is left out). Only an answer is remembered, never a failure.

### 2. One caller per question

`lead` takes a lock (`SET NX`, `lock_seconds` 15) with a random token. Other callers asking the same question wait for the answer (`wait_for`), polling from 0.5 s backing off to 2 s with jitter — Upstash bills per command — and ask for themselves only if the leader fails or the lock lapses. The lock is released by a Lua compare-and-delete (M31), so a lock that expired and passed to someone else is never deleted. Since M35 the answer is kept **before** the lock is released: a race in which the lock went first let a waiter pay for the same call. A lock only ever saves money; it never stops a search.

**Round trips** (M35, SPEC 3.61). Upstash bills and delays per command, so the guard batches them: a miss now costs **3** Redis commands (was 6), a hit **1** (was 2), and a waiter's poll **1** (was 2).

### 3. A breaker per provider

A 429 that outlasts the retries opens the breaker at once (for `Retry-After` if given); `breaker.failures` (3) failures inside `window_seconds` (60) open it for `open_seconds` (60). While it is open every caller leaves that provider alone, and a search ends short saying so. `wera providers status` shows it; `wera providers reset <provider>` closes it early (listed providers only; an `ats-<vendor>` breaker just closes on its own after 60 s).

### 4. Daily meters

Counts per provider per **UTC day**, every run and person counted, checked and incremented in one Lua script (`TAKE`, registered once per client) so two runs can't both pass the last unit.

| Setting (`config/wera.yaml` → `guard:`) | Value | Meaning |
|---|---|---|
| `daily.<provider>` | Adzuna 200, Careerjet 300, Himalayas 2,000, Arbeitnow 200, Jooble 300, Reed 1,000, USAJOBS 300 | The provider's day. Unlisted: no daily limit |
| `monthly.<provider>` | Serper 50,000, Firecrawl 5,000 | A plan's month, spread evenly: `daily = month ÷ 30` (about 1,666 and 166) unless `daily` names it. Serper's 50,000 are the credits bought before launch (M31) |
| `stop_at` | 0.8 | Searches stop at this share of the day |
| `scheduled_reserve` | 0.2 | An interactive search stops this much short of `stop_at`, so a scheduled run always finds its share |

So, for a provider with a day of `D`:

| Caller | May use up to |
|---|---|
| A scheduled search | `D × stop_at` |
| A person's search | `D × stop_at × (1 − scheduled_reserve)` |
| A Serper **lookup** (a lead's original, an aggregator copy, a preview read, "Read the full ad") | all of `D` — what searches leave is the lookups' reserve |

**Fair share.** Each account's searches are also held to its share of the searches' ceiling: the ceiling divided by the accounts that have called that provider today, never below `ACCOUNT_FLOOR` (5). A refusal says which: "today's daily budget is spent" or "your share of the day is used", and the run row lists its refusals. Lookups aren't split between accounts.

Every count is also written to `provider_calls_daily` (per account, per provider, per day: calls and refusals) as it happens, and the scheduler snapshots the Redis meters into it at 00:05 UTC. The view `provider_spend_daily` puts model spend beside it.

Since M45 (migration 0033) the table is one row per (day, provider, account), the day's total included (a unique index on `coalesce(account, '')`), and every write is one `INSERT … ON CONFLICT DO UPDATE` — before, two calls at the same moment could each add a row. Rows also carry `failures`, `rate_limited`, `latency_ms_sum` and `breaker_trips` ([Telemetry](Telemetry.md#provider-calls-m45)).

### Providers switched off (M45)

`providers_off: []` in `config/wera.yaml`, or the admin page's toggles (a `kv` override that wins), switches a provider off outright: `Guard.take` refuses it (`provider_off`, "switched off by an admin"), `open_for` reads as an open breaker for an hour, and a Firecrawl call isn't sent. See [Runbooks](Runbooks.md#kill-switches).

## Forecast and balances (M45)

`services/forecast.py` (`GET /admin/forecast`, the admin page's Forecast card): for Serper and Firecrawl, each UTC day's units (the larger of the midnight total and the sum of the accounts' rows, so today counts before midnight; Firecrawl's meter is in credits), the last 7 days and their mean, the month to date, what is left of `guard.monthly`, and `days_left = left ÷ mean`. For the models, `llm_calls` spend against the OpenRouter key's credit (from the last balance check) and `weekly_budget_usd` × the accounts that spent this week. A row is **low** below `balances.warn_below` (0.2) of its plan or under `balances.forecast_days` (7) days.

Hosted, the scheduler's `balance-check` (every 6 h at :40 UTC, tracked in `job_runs`) reads OpenRouter `/key`, Firecrawl `/v2/team/credit-usage`, Serper's month against `guard.monthly`, and `pg_database_size` against `balances.db_size_limit_mb` (8,192). Each low balance emails the admins, at most once per balance per 6 h; the result is kept in `kv` (`providerBalances`) for the Balances card. Self-hosted it isn't scheduled (SCH-05: nothing goes out on its own).

## Per-run and per-account caps

| Cap | Default | Scope |
|---|---|---|
| `max_serper_queries` | 50 | One search |
| `lookups_per_search` | 25 | One search; the job APIs take at most two-thirds, for Good matches |
| `max_credits_per_run` | 150 Firecrawl credits | One run |
| `max_pages` | 10 paid page reads | One run |
| `max_credits_per_week` | 600 Firecrawl credits | One account, any 7 days |
| `max_scored_per_day` | 100 scores | One account, any 24 hours |
| `weekly_budget_usd` | $1.50 of model calls | One account, last 7 days (capped when hosted, unless admin) |
| Firecrawl platform day | `guard.monthly.firecrawl ÷ 30` | Every account (`firecrawl_search.platform_allows`, M31): `firecrawl` is a guard provider, metered before every scrape, render, search and discovery query, beside each run's cap and each account's week |
| Discovery's Serper share | `discovery.gaps.serper_share` (10%) of the Serper day | The nightly gap searches (M36), never from the lookups' reserve |

See [Scoring](Scoring.md#the-daily-limit-match-05) and [Sources](Sources.md#firecrawl) for how each is counted.

## Plans (M47)

Hosted, each account's own limits come from its plan (`users.plan`, migration 0035) and `plans:` in `config/wera.yaml`, through one helper, `services/plans.plan_limits`. Every account is on `beta` during the beta (`default_plan`); Stripe will set the plan next week through `plans.set_plan`, the same function the admin page uses.

| Limit (`plans.<plan>.…`) | beta | standard | pro | Enforced by | Past it |
|---|---|---|---|---|---|
| `scores_per_day` | 100 | 100 | 250 | `Store.score_allowance` (any 24 hours) | Scoring waits (`DAILY_CAP`), as before |
| `weekly_budget_usd` | $1.50 | $1.50 | $4 | `gateway.weekly_limit` (last 7 days; admins exempt) | `BUDGET_REACHED` (402) |
| `searches_per_day` | 6 | 6 | 15 | `Store._start_runs`: board searches started in any 24 hours, scheduled and manual alike | A click: 429 `PLAN_LIMIT`, saying when the next frees. A schedule: the search is left out, the free channels still run (`skipped` in `job_runs` when the search was all it had) |
| `serper_per_month` | 1,500 | 1,500 | 4,000 | `provider_guard`: `wera-meter:month:serper:{YYYY-MM}:{account}`, checked and counted in one step before the day's `TAKE` | The search's Serper client stops (`plan_month`): no Serper tiers and no Firecrawl stand-in, but the job APIs and the corpus still search; the run lists a `month` refusal |
| `firecrawl_per_week` | 600 | 600 | 1,500 | `Store.firecrawl_week_cap`, wherever `max_credits_per_week` was read | A run stops paying and ends `partial`, as before |

**Precedence:** the plan's values, then an admin's per-account weekly budget (`/admin`, `adminWeeklyBudgetUsd`), which wins over the plan's. **Self-hosted** (and the `local` account on any install) no plan applies: the platform values above (`max_scored_per_day`, `weekly_budget_usd`, `max_credits_per_week`) and no searches-a-day or Serper-a-month cap, exactly as before plans.

The Serper month is set for a pass by `plans.provider_caps` (a context variable, carried onto the pass's threads like the account): around every intake pass (search, Find more, scheduled or not) and a preview's or full ad's click lookup. A call the day refuses, or Serper doesn't charge, is given back to the month too. A pooled run (the harvest, the pre-warm) and the platform's discovery count on no account's month. Settings → **Your plan** (hosted, read-only during the beta) shows each limit with what is used (`GET /account/plan`).

## The crawl cache

`wera_agent/sources/crawl_cache.py` (SRCH-10): a short-term cache in front of Firecrawl, in the global Postgres table `crawl_cache` (key, kind, payload, `stored_at`, `expires_at`), shared by every account.

| Kind | Kept | Why |
|---|---|---|
| A search's results | `search_minutes` 360 (6 h) | A stale search hides jobs that exist, so this is the short one |
| A read page's card | `card_minutes` 2,880 (48 h) | A posting's text doesn't change after it is posted |
| A page read that yielded no job | `unreadable_minutes` 2,880 | Such a URL never becomes a job, so nothing else stops it being paid for again |

`max_entries` 20,000 (M31; was 500), `max_payload_bytes` 200,000. Expired rows are pruned at the start of each run. A transport failure is never cached. A relative date ("2 days ago") is resolved to an absolute one before a card is stored, so a cache hit never makes a posting younger. Each run reports `credits_saved` beside `credits_used`. `crawl_cache.enabled: false` gives a cold run. Dropping the table costs credits, never data.

## The board cache

An ATS board's raw answer, in Redis as `ats:{vendor}:{token}` for 20 hours (`BOARD_TTL_SECONDS`), so two accounts watching one employer are one request. Under 24 hours so the next morning's run fetches again. Not under `wera:`, so "Clear jobs" leaves it. Beside it, `Guard.pace(host)` allows one request a second per host through `wera-meter:pace:<host>`, and **goes ahead anyway after 5 s** of waiting: it can slow a fetch, never stop one. That is right for a person's watchlist run, which must finish; the crawler uses the limiter below instead. The board cache is used by the per-account (`legacy`) watchlist and goes once every account reads the corpus — at 20,000 boards it would be gigabytes.

## The crawler's rate limiter

`wera_agent/crawler/ratelimit.py` (M32). The crawler sends tens of thousands of requests a day, where "send anyway" is exactly the burst a board's operator notices, so:

- **A token bucket per host**: `rps` tokens a second up to `burst`, in one Lua script, so every crawler process takes from the same bucket. `crawler.hosts` sets each host (`*.recruitee.com` names every tenant subdomain); an unlisted host gets `default_rps` 1, `default_burst` 2. Greenhouse, about 54% of boards, gets 2 a second.
- **A cap per vendor** across all of its hosts (`crawler.vendor_caps`): each Recruitee employer is its own subdomain, but twenty at a second each would be twenty a second to one infrastructure. A request takes a token from both buckets in the same script.
- **AIMD.** A 429 or a 5xx halves that host's rate (never below a sixteenth), and a `Retry-After` holds the host until then; each success adds a tenth back, never past the configured rate. A host left alone for an hour starts again at full rate.
- **It waits for a turn**, up to `max_wait_seconds` (30), then says no: the board is left for the next cycle rather than sent without a turn.
- Without Redis the same buckets live in the process alone. Keys are under `wera-meter:crawl:` (host buckets, vendor buckets, and grants counted in ten-minute buckets for `wera crawl status`), so "Clear jobs" leaves them.

The job-API harvest and pre-warm are paced by the same limiter (`harvest.hosts` over `crawler.hosts`; Himalayas allows 60 a minute).

Unchanged bodies are skipped by hash (`companies.body_hash`): an unchanged answer writes nothing. `wera crawl probe <vendor:token>` reports whether a board supports conditional GETs (ETag, Last-Modified, a 304); they aren't sent yet.

## The embeddings cache

`wera_agent/nodes/prefilter.py:embed_cached`. The local embedder (fastembed, `BAAI/bge-small-en-v1.5`, 384 dimensions) ranks leads and postings against the CV, decides the title rule's "close in meaning" (cosine ≥ 0.80) and orders the shortlist. Vectors are looked up in this process's dict, then Redis (`wera:emb:<model>:<sha1 of the text>`, float32 bytes, 14 days, one `MGET`); only the texts in neither are embedded, in one batch, and written back to both. A slow or failing Redis is a miss, and Redis is then left alone for 60 s. Demo mode's hash embedder never touches Redis. The model is loaded in the background when a worker starts.

## What lives in Redis

| Prefix | What | Kept | Cleared by "Clear jobs" |
|---|---|---|---|
| `wera:answer:<provider>:<hash>` | Shared provider answers | 3 h default; Serper 6 h; job APIs 1 day | yes |
| `wera:lock:<key>` | Who is fetching an answer | 15 s | yes |
| `wera:…` queue, pool, tiers, `wera:read:<reader>`, `wera:seen:<url>` | The search queue for a plan, the ranked pool, what each reader read, rejected postings | queue 24 h; seen and read 7 days | yes |
| `wera:asked:<pool>` | Rotation memory: what a pool's searches sent | 7 days | yes |
| `wera:robots:<host>` | robots.txt verdicts | 7 days | yes |
| `wera:hunt:<run>` | Listings already hunted this search | 1 day | yes |
| `wera:person:<run>` | The person's IP and browser, for Careerjet | 1 hour | yes |
| `wera:emb:<model>:<hash>` | Embedding vectors | 14 days | yes |
| `wera:arbeitnow:matched:…` | The day's Arbeitnow matches per titles and countries | 24 h | yes |
| `wera-meter:used:` / `account:` / `active:` / `refused:` | Daily meters, fair share, refusals | 3 days | no |
| `wera-meter:month:<provider>:<YYYY-MM>:<account>` | An account's calls this month under its plan's cap (M47; Serper) | 35 days | no |
| `wera-meter:breaker:` / `fails:` | Breakers | while open | no |
| `wera-meter:pace:<host>` | Per-host pace (the watchlist's) | 1 s | no |
| `wera-meter:crawl:host:` / `vendor:` / `requests:` | The crawler's token buckets, vendor caps and request counts | 1 h; counts 2 h | no |
| `ats:<vendor>:<token>` | Board answers | 20 h | no |

"Clear jobs" (SRCH-27, `allow_clear_jobs`, off by default) deletes `wera:` keys with the jobs, but never the meters, breakers or board cache: what bounds an invoice or protects a provider mustn't reset because someone started their job hunt over.

## Where today's limits break

The M30 scale simulation (`scripts/simulate_scale.py`, SPEC 3.54) found, under typical use:

| Limit | Breaks at about |
|---|---|
| Serper (at 250/day, before the 50k plan) | 10 users |
| Firecrawl (5,000/month) | 15 users |
| Adzuna, Careerjet | 50 users |
| Jooble, the serial 06:30 watchlist pass | 100 users |
| Himalayas, the 07:20 sweep | 1,000 users |

Greenhouse's one request a second per host holds past 100,000 users because boards are shared. See [Evals](Evals.md#the-scale-simulation).

## What brings these under the limits

The M31–M36 work moved the break points above: Serper at the purchased plan (50,000 a month), shared and pre-warmed job-API answers, and the matcher in place of the serial watchlist pass (once accounts are switched to `corpus`). Corpus-first search (`search.corpus_first`, not built yet) is what brings Serper demand under the limit at 10,000 users. Re-run the simulation (M38) to see the new break points.

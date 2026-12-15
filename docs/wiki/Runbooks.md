# Runbooks

Known failures, how to recognise them, and what to do. Commands run from `services/agent/` unless they say otherwise. Never paste a key or a password into an issue, a chat or a log while working through these.

## OpenRouter key limit

**Symptoms.** Every model call fails at once. Runs end with `LLM_KEY_LIMIT`: "The API key has reached the spending limit set on the key itself…". Settings → Test connection reports the key with nothing left. OpenRouter itself answers `403 Forbidden` with "Key limit exceeded (total limit)" (or daily, weekly, monthly).

**Why.** The OpenRouter key carries its **own credit limit**, separate from the account's balance, and OpenRouter checks the key's limit first. A key at its limit fails even with money in the account; **topping up does not lift it**. A 403 here is not a bad key.

**Check** (read-only, with the key from your environment):

```bash
curl -s https://openrouter.ai/api/v1/key -H "Authorization: Bearer $LLM_API_KEY"      # limit, limit_remaining, usage
curl -s https://openrouter.ai/api/v1/credits -H "Authorization: Bearer $LLM_API_KEY"  # the account's credit
```

**Fix.** The key's owner raises or clears its limit at openrouter.ai → Settings → Keys. No restart needed.

**Not to be confused with:**

| Code | Means | Fix |
|---|---|---|
| `BUDGET_REACHED` | WERA's own weekly budget for the account (`weekly_budget_usd`, last 7 days) is spent | Wait for the week to roll, or raise it in Settings (hosted: admins only) |
| `LLM_QUOTA` | OpenRouter wouldn't accept the request on the account's remaining credit (it reserves the whole token budget up front) | Top up, or a cheaper model / lower `max_tokens` |
| `LLM_AUTH_FAILED` | The key was rejected | Check `LLM_API_KEY` |
| `LLM_RATE_LIMITED` | The provider asked WERA to slow down | Wait; it is retried and falls back per tier |

## Supabase unreachable

**Symptoms.** `pnpm dev` stops at `[prep]` with "Can't reach the database at … Is a VPN on, or the password out of date?", or requests time out after about 10 s. TCP to the pooler opens but the Postgres handshake never completes, and Supabase's pooler (Supavisor) logs show **no attempt at all** — which means the path, not Supabase.

**Causes seen.**

- The direct database host is **IPv6-only**; a machine without an IPv6 route can only use the **session pooler** (port 5432; copy its host from the dashboard's Connect panel).
- **VPN clients** and corporate security suites with socket filters swallow the pooler handshake. Their background daemons can keep doing it while "disconnected".
- **Some managed Wi-Fi networks** let TCP to 5432/6543 open and then drop the handshake.

**Fix.**

1. Quit the VPN or security client completely (not just disconnect), and retry.
2. If it still hangs, change network: a phone hotspot connected in well under a second when a managed network didn't.
3. `password authentication failed` means the network is fine: the password is wrong or was rotated. **Don't retry guesses** (risk of an IP ban); reset it in the Supabase dashboard and update `DATABASE_URL`.
4. While the pooler is unreachable, read-only queries still work over HTTPS through the Supabase SQL editor (or its MCP `execute_sql`).

Quick test: `psql "$DATABASE_URL" -c 'select 1'` with a short `connect_timeout`.

## Restarting dev after Python changes

**Symptoms.** A change to `wera_agent/` has no effect; in development the shell shows "The agent is running older code than the app. Restart `pnpm dev` to use the latest." (SET-08: the web app compares its fingerprint of `wera_agent/**/*.py` with the agent's `/healthz` `codeVersion`). A new route answers "that doesn't exist".

**Why.** `pnpm dev` runs `wera serve` without reload (one worker, and the scheduler in its own process); Next.js hot-reloads, the agent doesn't.

**Fix.** Ctrl+C, then `corepack pnpm dev`. `[prep]` applies any new migration. Runs that were in flight are marked `failed` with `INTERRUPTED`; start them again.

**If `next dev` exits on start** with "Your version of Next.js is affected by a known security vulnerability" and upgrade instructions: a new advisory was published for the pinned Next.js. Retrying the start works. Run `pnpm audit --prod`, and upgrade only to the patched same-minor version, deliberately — not from the tool's nudge.

## A stuck run

**Symptoms.** The run panel's bar doesn't move for minutes, a detail line such as "Scoring 1 of 1" never changes, or a new search answers `409 RUN_ACTIVE`.

1. **Read what it is doing.** The run's `phase`, `detail` and `log` (`GET /intake/runs/{id}`, or the run panel), and its trace in Logfire. A long silence is usually one slow call: a model task can take up to 300 s across attempts (180 s a call), and a provider lock wait up to 15 s.
2. **Cancel it** (the run panel, or `POST /intake/runs/{id}/cancel`). Cancellation is checked between steps, so it lands after the current call.
3. **If the process behind it died** (the run says running but nothing in Logfire moves), restart `pnpm dev` or the container. Start-up marks every account's leftover `running` rows `failed` with `INTERRUPTED` (`main.settle_orphaned_runs`), which frees the account.
4. **If the whole agent froze**, look in `data/logs/stalls.log`: the watchdog dumps every thread's stack when the request loop doesn't answer for 3 s (`wera_agent/watchdog.py`).
5. **Common causes:** the database path (see above), a provider hanging past its timeout, or a pool thread that lost its account (work handed to a thread without `tenancy.carried` fails its foreign key and hangs the run).

## Redis down

**Symptoms.** A search refuses to start with `REDIS_DOWN`: "Start Redis to search: `brew services start redis` (or set `REDIS_URL`)". `wera providers status` prints the same.

**What still works without Redis.** The watchlist and inbox run (each board is fetched with nothing shared), the guard does nothing (no shared answers, no breakers, **no daily meters**: only the per-run, per-week and per-day caps in the database still bound spend), embeddings are recomputed, Firecrawl's platform meter allows everything. Nothing is corrupted.

**Fix.**

- Local: `brew services start redis`, then `redis-cli ping` → `PONG`. Check `REDIS_URL` (default `redis://127.0.0.1:6379/0`).
- Upstash: check the database is up and within its plan's request and bandwidth limits in the Upstash console, and that `REDIS_URL` is its `rediss://` URL.

No restart is needed: the client re-checks Redis on the next call. The search queue is rebuilt by the next search.

## A provider breaker is open

**Symptoms.** A search ends short naming a provider ("… is paused", or a breaker in the step log); `wera providers status` shows it open:

```bash
uv run wera providers status
# illustrative output:
#   serper     breaker open 42s (3 failures in 60s, the last HTTP 503)   used today 812 of 1666   1204 shared answer(s)
uv run wera providers reset serper    # close it early
```

**Why.** A 429 that outlasted the retries opened it at once (for the provider's `Retry-After` if given), or 3 failures within 60 s did. While open, every caller leaves that provider alone for `breaker.open_seconds` (60). It closes on its own.

**What to do.** Usually nothing: wait a minute. Reset early only once the cause is fixed (a key renewed, an outage over) — a 429 means the provider asked WERA to slow down, and resetting just asks again. `wera providers reset` accepts the providers in `PROVIDERS` (`serper`, `firecrawl` and the job APIs). An ATS vendor's breaker (`ats-greenhouse`, …) can't be reset from the CLI; it closes after 60 s, and boards held back meanwhile aren't counted as failures.

**A job API refused WERA (401/403).** Since 9 Dec such an answer opens that API's breaker for an hour, for every search (`feeds.REFUSED_SECONDS`), and the step log names it. For Careerjet it almost always means the call came from an address not registered on the publisher account, or without `CAREERJET_REFERER`; for ReliefWeb an appname that isn't approved. Fix the registration or the key first; resetting only buys one more refused call.

**"Used today N of D" at its limit** is not a breaker: the day's budget is spent. Searches stop at `stop_at` of the day (lookups go on to the whole day); the meters reset at 00:00 UTC. Raise `guard.daily` or `guard.monthly` in `config/wera.yaml` only when the provider plan really allows more.

## The crawler and the matcher workers

Both are off by default. Commands from `services/agent/`; live checks off VPN (see [Supabase unreachable](#supabase-unreachable)), on a real database, never in demo mode.

**Starting.** Locally: `uv run wera crawler` (refuses unless `crawler.enabled`; `--force` to run anyway) and `uv run wera worker`. In the container: `WERA_CRAWLER=1` and `WERA_MATCHER=1` (`scripts/container-start.sh` starts `wera crawler --force` and `wera worker` beside the scheduler; if either exits, the container stops like any other process). Both stop cleanly on SIGINT or SIGTERM; a board or account they held is released when its lease runs out (10 and 15 minutes).

**A step at a time** before leaving it running:

```bash
uv run wera crawl probe greenhouse:<token>   # one read: status, size, ETag/Last-Modified, whether a 304 comes back
uv run wera crawl once --limit 5 --embed      # the 5 boards most due, then embed their new postings
uv run wera crawl status                      # boards due and leased, postings open and closed, last hour's requests per host
```

**Healthy looks like:** `crawl status` shows postings filling, nothing leased for long, and each host's requests in the last hour within its rate (`crawler.hosts`; Greenhouse 2 a second, most others 1). A host far under its rate after 429s is AIMD backing off; it recovers by itself.

**Problems.**

| Symptom | Likely cause | What to do |
|---|---|---|
| Boards stay leased | A crawler died mid-read | Nothing: the lease (`lease_seconds` 600) lapses and another worker takes it |
| A host's rate stuck low, many 429s | The host is limiting WERA | Lower its `rps` in `crawler.hosts`; never raise it past what the host allows |
| Postings never close for a board | Its reads are truncated (page cap) or failing | A truncated or failed read closes nothing by design; check `last_status` in `companies` |
| Postings without vectors pile up | The embed loop is off or starved | `crawler.embed.enabled`; `wera crawl once --embed` catches up |

**The matcher.** Switch an account over only after it passes the recall gate:

```bash
uv run wera match compare --account <id>      # recall vs the per-account path; the gate is >= 98%
uv run wera match mode --account <id> shadow  # optional: compare on every watchlist run, save nothing from it
uv run wera match mode --account <id> corpus  # this account reads the corpus; `default` drops the override
uv run wera match queue --account <id>        # queue a pass now
uv run wera worker --once                     # run the due accounts, then stop
uv run wera match status                      # queued, due, leased, failing; the last shadow comparison
```

A low `compare` recall with a low **coverage** figure means the corpus doesn't hold that account's boards yet (crawl them first), not a matcher fault. A failing account is retried after `retry_minutes`, doubling. To go back, `wera match mode --account <id> legacy`.

## Harvest, pre-warm and discovery passes

All scheduled passes are off until switched on in `config/wera.yaml` (`harvest.enabled`, `harvest.prewarm.enabled`, `discovery.saved|retag|gaps.enabled`), and each also runs by hand whatever the switch says. Dry-run first:

```bash
uv run wera harvest --dry-run                 # what would be asked of each API; --feed himalayas for one
uv run wera prewarm --dry-run                 # the most-asked questions it would send
uv run wera discover saved --limit 20         # boards named by saved jobs' and feed postings' links
uv run wera companies retag --dry-run         # role families and countries from each board's postings
uv run wera discover gaps                     # Serper site: queries where demand outruns the corpus
uv run wera discover commoncrawl --vendor pinpoint --limit 20   # by hand only
```

**Measuring them live.** Compare API calls per search before and after from `provider_calls_daily` (calls and refusals per provider per day) and `wera providers status`. The harvest and pre-warm spend the scheduled reserve on the `_platform` account, never a person's share; gap discovery takes at most 10% of the Serper day and never the lookups' reserve. A gated vendor's board found by a pass is recorded out of service, never fetched: switch the vendor on (`ats_vendors.<v>.enabled` and `terms_reviewed_on`) only after reading its terms.

## Other quick checks

| Symptom | Likely cause | Fix |
|---|---|---|
| "The WERA agent service isn't running" (`AGENT_DOWN`) | The agent exited or never started | Read the `[agent]` and `[prep]` lines in the `pnpm dev` output |
| `AGENT_NOT_CONFIGURED` | The web server has no `AGENT_TOKEN` | Start through `pnpm dev`, which sets it for both |
| `AGENT_TIMEOUT` (504) | The agent accepted the request and didn't finish in 30 s | It may still be working; reload. Check for a stuck run |
| No real jobs, fictional ones shown | `WERA_DEMO_MODE` is unset or `true` (the default) | Set `WERA_DEMO_MODE=false` and restart |
| "The scoring limit of 100 jobs in 24 hours is used up" | MATCH-05 | It says when the next slot frees; or turn the daily limit off in Settings |
| A run ends `partial` with "the 10 paid page reads a run may make were used" | `max_pages` / `max_credits_per_run` | Expected on a heavy run; watch `fallbackPages` |
| `wera telemetry archive` fails with 401 "Invalid read token" | `LOGFIRE_READ_TOKEN` holds an organisation API key or the write token | Create a project read token in Logfire |
| Nightly backup fails | `pg_dump` not on `PATH`, or `DATABASE_URL` isn't Postgres | Install Postgres client tools; check the URL |
| A watched board stopped appearing | Retired after failures on 3 separate days | `companies.enabled` is false; discovery revives it once a live fetch confirms it. Pinning it (`pinned: true` in `config/companies.yaml`) stops it being retired again but doesn't revive it |
| A Workday, Rippling, Breezy or Manatal board is never read | Removed 14 Dec: their terms don't allow commercial use | Nothing to do; stored boards stay inert. A board of a vendor switched off in `ats_vendors` is held the same way until `enabled: true` |
| `wera docs generate --check` fails in CI | The CLI or `WeraConfig` (or `config/wera.yaml`) changed | `uv run wera docs generate` and commit the two pages |

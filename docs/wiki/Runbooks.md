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

## Kill switches

Stop one kind of work at once — a runaway bill, a provider misbehaving, a bad deploy of the scorer — from **/admin → Kill switches** (audited `kill.set`; hosted needs aal2), or in `config/wera.yaml` (`kill:` and `providers_off:`; the page's override wins). In force on every process within 10 s, no restart.

| Switch | What stops | What a person sees |
|---|---|---|
| `search` | Every new search or intake run (`Store.start_runs`), manual and scheduled | `503 SEARCH_PAUSED` "Searching is paused by an admin"; a scheduled run is recorded `skipped` in `job_runs`, no alert |
| `scoring` | Every fit score: the day's allowance reads 0 | Jobs wait unscored with "Scoring is paused by an admin"; "score more" is a `503 SCORING_PAUSED` |
| `crawler` | The crawler's workers claim no board; `wera crawler` idles and looks again | Nothing directly; the corpus stops refreshing |
| `harvest` | The job APIs' daily harvest asks nothing (`job_runs`: skipped) | Nothing directly |
| `providers_off` | That provider is refused by the guard, like a breaker open for an hour; Firecrawl calls aren't sent | A search goes on with the other sources; the step log says "switched off by an admin" |

Turn a switch back off on the same page. `GET /admin/kill` shows who last set them and when.

## A provider balance is low

**Symptom.** An email "WERA: <name> is running low" (hosted; at most one per balance per 6 h), or a red row in /admin → Balances or Forecast.

**What to do.** OpenRouter: raise the key's own limit at openrouter.ai/settings/keys (a top-up doesn't lift a key limit; see [OpenRouter key limit](#openrouter-key-limit)). Firecrawl: top up or upgrade the plan, then update `guard.monthly.firecrawl`. Serper: buy credits and raise `guard.monthly.serper`. Database: prune (`wera crawler` prunes closed postings; the telemetry archive) or move Supabase to a bigger plan, then set `balances.db_size_limit_mb`. To stop the spend now, throw the matching [kill switch](#kill-switches) or switch the provider off.

## Uptime pinger on /readyz

`GET /readyz` on the agent needs no token (like `/healthz`) and answers `{"ok": …, "checks": {"db", "redis", "scheduler"}}`: 200 when the database answers `select 1`, Redis a ping and the scheduler's heartbeat is under 90 s old; 503 otherwise (demo mode checks the database only). Point an uptime monitor (Better Stack, UptimeRobot, Fly checks) at `https://<agent host>/readyz` every 1–5 min, alerting on any non-200; keep the container's own liveness check on plain `/healthz` so a Redis outage doesn't restart the agent. A 503 names the failing check: see [Redis down](#redis-down), [Supabase unreachable](#supabase-unreachable) or [Scheduled jobs didn't run](#scheduled-jobs-didnt-run).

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

## Scheduled jobs didn't run

Every scheduled job writes a `job_runs` row (15 Dec, M44). Start there:

```sql
select job, account, started_at, status, error, detail
from job_runs order by started_at desc limit 50;
```

| What you see | Cause | Fix |
|---|---|---|
| No rows at all since a time | No scheduler is running, or none holds the lock | `curl -s localhost:8000/healthz?deep=1`: `checks.scheduler.heartbeatAgeSeconds` over 90 means no leader. Check the `[sched]` lines in `pnpm dev` (or the container log) for "holds the lock" / "waits". Start `wera scheduler` |
| "Another scheduler (host:pid) holds the lock; this one waits" | A second scheduler (a laptop beside the container) is the leader | Intended: only one runs jobs. Stop the one you don't want; the other takes over within 90 s. To see the holder: `redis-cli get wera:scheduler:leader` |
| `missed` rows, and a "missed its slot" email | The machine slept or the process was down through the slot (more than 2 h late) | The backup, rollup and harvest catch up a minute after the next start when their last ok run is over a day old; the intake waits for its next slot |
| `failed` with an error | The job raised; the email has the error | Fix the cause (the table in "Other quick checks"); the alert repeats at most every 6 h per job |
| `skipped`, `detail.reason` "channel off in the search profile" | The account's inbox (or watchlist) channel is off | Intended; the person turns it on in their search profile |
| `skipped`, `detail.retryAt` | A run was already going for that account | A `<job>:retry` row follows 10 minutes later; a second clash is skipped until the next slot |
| A harvest or discovery job missing after switching it on | The reconcile hasn't run yet | Within a minute of saving `config/wera.yaml` (it re-reads the file when its mtime moves); no restart |
| No alert emails | `ADMIN_EMAILS` empty and no admin account, or `RESEND_API_KEY`/`EMAIL_FROM` unset | Set them; the agent logs "No admin to tell" when there is no one |

Times: platform jobs are UTC; the intake and each scheduled search are in `scheduler.timezone` (`config/wera.yaml`, default Europe/London).

## Alerts inbox

One mailbox (`ALERTS_IMAP_HOST`, `ALERTS_IMAP_USER`, `ALERTS_IMAP_APP_PASSWORD`, folder `ALERTS_FOLDER`) serves every account through **plus-addressing** (15 Dec, M44). Each account has `<local>+<tag>@<domain>`, shown in Settings → Job-alert inbox; the tag is a random 10-character token stored in the account's `kv` row `inboxTag`. The mailbox provider must deliver `alerts+anything@domain` to `alerts@domain` (Gmail, Fastmail and Microsoft 365 do), and the alerts must land in `ALERTS_FOLDER` (a filter on `to:alerts+*` or `deliveredto:` works).

The `inbox-check` job reads the mailbox once per slot from a platform-wide last UID (`kv` `_platform`/`inboxRouteLastUid`), routes each message by the tag in `Delivered-To`, `X-Original-To`, `To` or `Cc` (only addresses at the mailbox itself count), and runs each account's intake on its own mail. Its `job_runs.detail` counts `checked`, `routed`, `untagged` and `unknownTag`.

| Symptom | Cause | Fix |
|---|---|---|
| `untagged` climbing | Alerts sent to the bare mailbox address | Nobody's: they are skipped. Ask the person to use the address from Settings. Self-hosted with only the `local` account, the whole mailbox is read as before and no tag is needed |
| `unknownTag` | A tag no account has (a typo, or a deleted account) | Skipped; nothing to do |
| An account's alerts never arrive | Their daily intake is off, or their inbox channel is off (`skipped` rows) | Turn on daily intake in Settings and the inbox channel in the search profile; "Check now" reads only that account's tag |
| A job site's confirmation email for the new address | It lands in the shared mailbox, not the person's | An admin opens the mailbox and passes the link on |
| Re-read everything | | Delete the platform last UID: `delete from kv where user_id = '_platform' and key = 'inboxRouteLastUid';` (the next read goes back 14 days; jobs are de-duplicated) |

## Rotating the agent token

**When.** `AGENT_TOKEN` may have leaked (it was pasted somewhere, a log or a screenshot showed it, someone who had the container's environment left), or on a schedule. Whoever holds it can act as any account on the agent, which believes `x-wera-user`, `x-wera-email`, `x-wera-email-verified` and `x-wera-aal` because the token came with them (15 Dec, M42).

**Where it lives.** `pnpm dev` (`scripts/dev.mjs`) and the container (`scripts/container-start.sh`) make a fresh random token on every start unless `AGENT_TOKEN` is set, and hand the same value to the web app and the agent. Nothing else stores it.

**Rotate.**

1. If `AGENT_TOKEN` is pinned (in `.env.local`, the task definition, Secrets Manager or SSM), delete it or replace it with a new value: `python3 -c 'import secrets; print(secrets.token_hex(32))'`. Unset is better: each start then makes its own.
2. Restart **both** processes together: `pnpm dev` again locally; a new task (or `docker restart`) for the container. Restarting only one leaves them with different tokens, and every page answers `AGENT_NOT_CONFIGURED` or `UNAUTHORIZED` until the other restarts.
3. Check: the app loads signed in; `curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer <old token>" http://127.0.0.1:8787/nav` from inside the host answers `401`.
4. If the old token may have been used: look for requests the web app didn't make in Logfire (agent spans whose `x-wera-user` has no matching web span), and read `admin_audit` on `/admin` for admin actions nobody remembers.

The agent listens only on loopback (`127.0.0.1:8787`) and only the web app is published, so a leaked token is usable only from the same host. Rotating it is still the fix.

## A deploy failed

`scripts/deploy.sh <env-file> <tag>` (15 Dec, M48) prints `[deploy]` lines; see [Deploying](Deploying.md).

| What it said | What happened | Fix |
|---|---|---|
| "Migration failed; nothing was restarted" | `wera migrate` with the new image failed; the old container still serves | Read the Alembic error above it. Fix the migration and tag again. Nothing to roll back |
| "Not ready after 240s" or "exited during start-up", then "Rolling back to …" | The new container never answered `/readyz` (or `/healthz`) and `/login`; its last 60 log lines are printed; the old container is running again | Read those lines (often a missing env var, or `wera prepare` failing). `docker logs wera` now shows the old one. Fix and deploy again |
| "This release migrated A -> B; the old image stops at a revision it doesn't know" | The rollback restarted the old container, but its `wera prepare` can't find revision B, so it exits | Prefer fixing forward (a new tag). If you must go back: run the printed `alembic downgrade A` command (it drops what B added), then `docker start wera`. `DEPLOY_AUTO_DOWNGRADE=1` does this on its own next time |
| "Found wera-previous from an interrupted deploy" | A deploy was cut off between stopping the old container and starting the new one | The script put the old one back first; nothing to do |
| `docker pull` denied | The host isn't logged in to GHCR, or the package is private to another account | `echo <PAT with read:packages> \| docker login ghcr.io -u <github user> --password-stdin` on the host, once |

To go back to the tag before the last good deploy on purpose: `scripts/deploy.sh <env-file> previous`.

## Restoring a backup (the drill)

Do this once before the beta and then monthly, so the first restore isn't during an outage. It never touches production: the target is a scratch database.

1. **Make a target.** A Supabase branch of Wera Flow (dashboard → Branches → Create branch; paid plans), a free scratch Supabase project, or a local Postgres: `createdb wera_drill`. Note its session-pooler URL.
2. **Pick a copy.** On the host: `docker exec wera wera backup list` (or `.venv/bin/wera backup list` with the bucket env set locally). Take last night's S3 key.
3. **Restore.** `wera backup restore --from 2026-12-14 --to 'postgresql://…/postgres?sslmode=require' --schema public` and type the database name when asked. `--schema public` is for a Supabase target, whose `auth`, `storage` and other schemas already exist and belong to Supabase; a local scratch database takes the whole dump without it. `pg_restore` warnings about roles or extensions that exist already are expected; it fails on real errors.
4. **Check it.** Against the target: `select count(*) from users; select count(*) from jobs; select max(created_at) from job_runs;` — counts close to production's and a latest row from before the dump time. The `postings` table is empty by design (schema only).
5. **Write it down.** The date, the key, how long it took, any errors: in the decision log or the ops notes. Delete the branch or scratch database afterwards (it holds personal data).

**A real restore** (production lost or corrupted) is the same restore into a new database, then pointing `DATABASE_URL` at it in the host's env file and `scripts/deploy.sh <env-file> <current tag>`. Restoring over the live database needs `--i-know` and is almost never right: restore beside it, check, switch. With Supabase PITR (paid add-on) a restore to a point in time from the dashboard loses less than last night's dump; see [Deploying](Deploying.md#supabase-point-in-time-recovery).

| Problem | Fix |
|---|---|
| "Refusing to restore over this install's own database" | Intended: `--to` is `DATABASE_URL`. Use another database |
| "pg_restore isn't on PATH" | Locally: `brew install postgresql@17`. In the container it is installed (`postgresql-client-17`) |
| `pg_restore: error: unsupported version (1.16) in file header` | The `pg_restore` is older than the `pg_dump` that wrote it; use 17 |
| "Couldn't download s3://…: NoCredentialsError" or `AccessDenied` | The machine has no AWS credentials, or the IAM policy doesn't cover that prefix ([Deploying](Deploying.md#backups-and-the-restore-drill)) |
| `backup-upload` rows are `skipped` | `WERA_BACKUP_BUCKET` isn't set in the host's env file: backups are on the host only |

## Rate limited, or a request refused as cross-site

**Symptoms.** `429 RATE_LIMITED` with `Retry-After` (sign-in: 10 tries a minute per IP; search and import starts: 10 a minute per account; any API call: 120 a minute per account; the agent: `ratelimit.per_minute`), or `403 CROSS_SITE` on a form post or API call.

**Fix.** A 429 clears itself within the minute. If real use hits it, raise the numbers in `apps/web/lib/server/ratelimit.ts` (`RULES`) or `config/wera.yaml` `ratelimit`. Unset `UPSTASH_REDIS_REST_URL` to switch the web limits off. A `CROSS_SITE` from WERA's own pages means the browser's address isn't `WERA_PUBLIC_URL` or the host the request reached (a second domain in front of the app): set `WERA_PUBLIC_URL` to the address people use. See [Security and admin](Security-and-admin.md).

## An admin is refused (NOT_ADMIN or MFA_REQUIRED), or /admin is a 404

- `NOT_ADMIN`: the address isn't in `ADMIN_EMAILS`, or it isn't confirmed in Supabase (Authentication → Users → the user's "Email confirmed"). Roles follow the list at each start and each request, so a removal takes effect at once and an addition on the next request.
- `MFA_REQUIRED`, or `/admin` is a 404 on hosted WERA: the session isn't at aal2. Settings → Two-step sign-in: turn it on, or confirm a code for this session. TOTP must be enabled in the Supabase project (Authentication → Multi-Factor).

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
| Nightly backup fails | `pg_dump` not on `PATH`, or `DATABASE_URL` isn't Postgres, or (15 Dec, M48) the S3 upload failed (`backup-upload` row `failed`) | Install Postgres client tools (the image has them); check the URL; for S3, the error names the bucket and key: check credentials and the IAM policy |
| A watched board stopped appearing | Retired after failures on 3 separate days | `companies.enabled` is false; discovery revives it once a live fetch confirms it. Pinning it (`pinned: true` in `config/companies.yaml`) stops it being retired again but doesn't revive it |
| A Workday, Rippling, Breezy or Manatal board is never read | Removed 14 Dec: their terms don't allow commercial use | Nothing to do; stored boards stay inert. A board of a vendor switched off in `ats_vendors` is held the same way until `enabled: true` |
| A job link, careers page or board won't import: "WERA only fetches public web pages, and … is a private network address" (`ADDRESS_NOT_ALLOWED`) | The URL, a redirect on the way, or the name's DNS answer is a private, loopback, link-local or metadata address, or the port isn't 80 or 443 (M41) | Intended: it's refused before anything is sent. If a real public board triggers it, check what its name resolves to (`dig +short <host>`); a VPN or Wi-Fi resolver that answers private addresses for public names will cause it. Off that network it reads |
| A CV upload is refused as "isn't a PDF inside", "has N pages" or "took too long to read" | M41's upload checks: the first bytes must match the extension, a PDF has at most 10 pages, a parse has 15 s | Export the CV again from the word processor, or paste the text |
| `wera docs generate --check` fails in CI | The CLI or `WeraConfig` (or `config/wera.yaml`) changed | `uv run wera docs generate` and commit the two pages |

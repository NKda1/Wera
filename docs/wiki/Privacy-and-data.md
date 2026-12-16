# Privacy and data

What hosted WERA stores about a person, where, and how it is exported and erased (SPEC HOST-04, HOST-06, PRIV-05; M43, 15 Dec). The public pages are `/privacy`, `/terms` and `/subprocessors` (`apps/web/app/(legal)/`). **They are drafts**: the checklist at the end of this page is what has to happen before launch.

## What is stored where

| Where | What | Kept |
|---|---|---|
| Supabase Postgres (EU, Ireland) | Every `ACCOUNT_OWNED` table (`wera_agent/db/session.py`): `master_cv` (every version), `contact`, `search_profile`, `settings`, `jobs`, `fit_reports`, `applications`, `documents` (pack CVs, letters, ATS reports, answers), `decisions`, `intake_runs`, `llm_calls` (metadata only, PRIV-03), `skill_notes`, `account_watches`, `job_preferences`, `job_signals`, `master_letter`. Also `kv` (the account's small state), `users`, and the global tables that name the account in an `account` column: `provider_calls_daily`, `match_queue`, `job_runs` (M44), `feedback` (M46: what the person sent with the Feedback button, with the page's path). `admin_audit` (M42) names an admin's account as `actor` or `target`. | Until the account is deleted |
| Supabase Auth (`auth.users` and its tables) | Email, password hash, confirmations, sessions, MFA factors | Until the account is deleted |
| Postgres, LangGraph checkpoint tables | The application graph's state per job, thread `job:{account}:{job_id}` (the local account's are `job:{job_id}`) | Until the account is deleted |
| Upstash Redis | See the key list below. Everything account-bearing has a TTL of three days or less | Up to 3 days |
| `data/backups/` (`db/backup.py`) | `pg_dump` of the whole database | 14 days (`KEEP_DAYS`) |
| Pydantic Logfire (EU) | Spans and logs: timings, errors, the account id, task names. Designed to leave out CV text, letters and contact details (`pii.py`, PRIV-03) | Logfire's retention (30 days on the current plan) |
| Local `telemetry.records` (migration 0011) | The Logfire archive, written by `services/telemetry_archive.py` | Everything after Logfire's 30 days: **no retention limit yet** |
| OpenRouter and the model hosts | CVs (contact details redacted by default), job ads, edits, per request | The providers' own policies |
| PostHog (EU, M46) | Page views (the path only, never a query string) and the browser's `upskill_opened`; the funnel events the agent sends (signup to applied: counts, flags and durations only). The person is the first 16 hex characters of the account id's sha256, never an email. Before consent the browser keeps nothing between page loads (`persistence: "memory"`, no cookie); after it, PostHog's `ph_*` cookie and localStorage entry. No session recording, autocapture, surveys or flags | PostHog's project retention |

**Files.** No account writes a file to disk. CVs, letters and packs are rows; a CV PDF is rendered on request (`export/cv_pdf.py`) and the web app's exports are built in memory. The data directory holds only backups, eval reports and logs. So erase and export have no files to handle; if a future feature stores an upload (Supabase Storage, S3, disk), add it to `services/erase.py` and to this page.

## Erase: `DELETE /account`

`wera_agent/services/erase.py`, `erase_account(account)`. The web route is `DELETE /api/account` (`apps/web/app/api/account/route.ts`), from Settings → Your data → Delete my account, which asks for `DELETE` typed.

In one transaction:

1. every `ACCOUNT_OWNED` table, children before parents (`Base.metadata.sorted_tables` reversed), so `documents` → `applications` → `fit_reports` → `jobs` never trip a foreign key. A new table added to `ACCOUNT_OWNED` is erased and exported with no change here, and `tests/test_erase.py` fills every table generically, so it is tested too;
2. the account's `kv` rows (never `_platform`'s id counter);
3. its rows in every table with an `account` column (`erase.ACCOUNT_COLUMN`, read from the schema: `provider_calls_daily`, `match_queue`, `job_runs`);
4. its `users` row;
5. `admin_audit`, when the table exists: the account's id is replaced with `erased` as `actor` or `target`, and one `account.erased` row is written with counts only;
6. on Supabase, `delete from auth.users where id = …`. The agent's database role (`postgres`) holds DELETE on `auth.users` (checked on Wera Flow on 15 Dec), and Supabase's foreign keys take sessions, identities and MFA factors with it. This is why the web app needs no service-role key (SEC-04). Off Supabase (SQLite, local Postgres without an `auth` schema) the step is skipped.

Then, each failure logged and never undoing the delete:

- the graph threads for every job id the account had (from `jobs`, `applications` and `decisions`, read before the delete);
- the scheduled search job (`scheduled-search:{account}`) is removed;
- the Redis keys below.

The **local account is refused** (409 `LOCAL_ACCOUNT`): erasing it would erase a self-hosted install. With `WERA_ADMIN_LOCAL_ACCOUNT` on, an admin's request acts as `local` and is refused too.

On success the web route expires every `sb-` cookie, and the screen loads `/`.

### Redis keys that carry an account

Inventoried on 15 Dec by grepping every Redis call in `sources/`, `crawler/`, `services/`, `graphs/`, `api/` and `nodes/`. The list is `erase.REDIS_KEYS`; a new key that names an account belongs there and in `_erase_redis`.

| Key | Type | What erase does |
|---|---|---|
| `wera-meter:account:{provider}:{day}:{account}` | string | deleted (SCAN) |
| `wera-meter:active:{provider}:{day}` | set | `SREM` the account |
| `wera-meter:pooled:{provider}:{day}` | set | `SREM` the account |
| `wera-meter:refused:{day}` | hash, field `{provider}\|{account}\|{daily\|account}` | `HDEL` the account's fields |
| `wera:person:{run_id}` | string: the searcher's IP and browser for Careerjet, an hour | deleted for each of the account's runs |
| `wera:hunt:{run_id}` | set: a run's found postings, a day | deleted for each of the account's runs |
| `wera:rl:agent:{account}:{minute}` | string: the agent's request limit (M42, `wera_agent/ratelimit.py`) | deleted (SCAN) |
| `wera:rl:{start\|api}:account:{account}:{window}` | the web app's `@upstash/ratelimit` windows (M42, `apps/web/lib/server/ratelimit.ts`), when it uses the same Redis | deleted (SCAN) |

Not account-bearing, so left: the shared pools and plans (`wera:pool:*`, `wera:queued:*`, `wera:seq:*`, `wera:tiers:*`, `wera:postings:*`, `wera:read:me-*`, keyed by industry and profile fingerprint), provider answers and locks, `wera:asked:*`, robots verdicts, `ats:*`, `wera-meter:crawl:*` and the embedding cache `wera:emb:*` (keyed by a hash of the text, with a TTL).

If Redis is unreachable at erase time the rows are still erased; every key above expires within three days.

## Export: `GET /account/export`

`erase.export_zip(account)`: a zip with `README.txt` and one `<table>.json` per `ACCOUNT_OWNED` table, plus `kv`, `users` and each `ACCOUNT_COLUMN` table, each holding only the account's rows as their columns (dates as ISO strings). Settings → Download my data links to `/api/account/export`, which passes the zip through. The local account may export.

Not in the export: Supabase Auth's own records (the email is in `users.json`), graph checkpoints (internal state; the pack documents are in `documents.json`), Logfire spans and the telemetry archive.

## Cookies and consent

The only cookies WERA sets today are Supabase's `sb-*` session cookies (strictly necessary) and `wera_consent` (the choice itself, a year). The banner (`lib/ui/CookieBanner.tsx`) is rendered by the root layout on hosted WERA only, and shown until a choice exists in the cookie or in localStorage (`wera.consent`). Settings → Your data can switch it.

PostHog (M46, `apps/web/lib/analytics.ts`) starts with `persistence: "memory"` unless `hasAnalyticsConsent()`, so before a yes it sets no cookie and stores nothing; `onConsentChange` (the `wera:consent` window event) switches it to `localStorage+cookie` on a yes and back to memory on "Only necessary". It respects Do Not Track. Page views are sent cookieless before consent too: they carry no identifier that outlives the page, and the account's hashed id only. The funnel events the agent sends (`wera_agent/analytics_events.py`) set no cookie and are not gated on the banner: they are server-side records of the account's own actions, hashed, with no content (the privacy notice should say so; see the checklist).

## Gaps

- **Logfire and the telemetry archive are not erased.** Spans can hold the account id (and log lines such as a provider's share being used by an account). Logfire ages them out in 30 days; the local archive keeps them indefinitely. Decide a retention for `telemetry.records` (or strip `user`/account attributes on archive) and say it in the privacy notice.
- **Backups** keep an erased account for up to 14 days. That is stated on the privacy page; restoring a backup would bring erased accounts back, so a restore runbook must re-apply erasures (keep a list of erased account ids, hashed, outside the backup).
- **OpenRouter and model hosts** keep request data under their own policies; check each route's zero-data-retention settings in OpenRouter.
- **A session token stays valid until it expires** (an hour) after its user is deleted. The web route clears the cookies; a stolen token could still call the agent until expiry, and `ensure_account` would recreate an empty account. Low risk; closing it needs a deny-list or the agent checking `auth.users`.
- The `wera:emb:*` cache may hold embeddings of CV text (keyed by hash, TTL); it can't be tied to an account and expires.
- No automated deletion of inactive accounts yet (the privacy page has a placeholder).
- **PostHog isn't erased by `DELETE /account`.** Its events carry only the hashed id, so they can't be tied back once the account row is gone, but a person can still ask; deleting the PostHog person (by `account_hash`) is a manual step in PostHog for now.

## Legal review checklist (before launch)

1. Fill every placeholder on `/privacy` and `/terms`: legal name or trading name, address, company number, ICO registration number, contact email, the liability cap, the notice period.
2. Register with the ICO and pay the data protection fee (a sole trader processing customer data almost certainly must).
3. Confirm each sub-processor's region and transfer mechanism (UK IDTA or the UK Addendum to the EU SCCs, or the UK Extension to the DPF for certified US companies) and sign each DPA: Supabase, Upstash, OpenRouter, Logfire, Resend, Serper, Firecrawl, Cloudflare, PostHog, AWS. Fill the bracketed regions on `/subprocessors`.
4. Check OpenRouter's data policy settings (no training, zero retention where available) and which model hosts the configured models route to; the privacy page says WERA's providers don't train on the data.
5. Decide the lawful basis wording for CVs that contain special category data (health, ethnicity, religion) a person chose to include; the page asks people to leave it out, which may not be enough.
6. Run a DPIA (large-scale processing of CVs with AI is likely to need one) and keep a record of processing (article 30).
7. Confirm the retention periods the page states: Logfire 30 days, Resend's delivery logs, and decide the telemetry archive's.
8. Confirm the age limit (16+) and the consumer-law wording in the terms with a solicitor.
9. Confirm the Careerjet IP and browser disclosure is acceptable, or ask Careerjet for an alternative.
10. PostHog (M46): check the banner text and that nothing is stored before consent (PECR; DevTools → Application shows no `ph_*` cookie or localStorage before "Allow analytics"); say in the privacy notice that cookieless page views and the server-side funnel (hashed id, counts only) are sent without consent, under legitimate interests, or gate them on consent too; sign PostHog's DPA (EU project).

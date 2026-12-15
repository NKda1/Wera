# The watchlist

The watchlist is employers' own public job boards (their ATS: Greenhouse, Lever, Ashby and nine more, four of them behind a terms switch; see [Sources](Sources.md#ats-vendors)). It is WERA's best source: the employer publishing its own vacancies, no key, no scraping, no credits, and a real ATS identity that makes de-duplication exact and closing a job reliable. The rule since October still holds: **discovery is paid and occasional; watching is free and daily.**

Code: `wera_agent/graphs/intake.py:from_watchlist`, `wera_agent/services/companies.py`, `wera_agent/sources/ats_feeds.py`, `wera_agent/sources/ats_discovery.py`, `wera_agent/services/company_import.py`, `wera_agent/services/board_discovery.py`, `wera_agent/graphs/recheck.py`, and for the corpus `wera_agent/crawler/` and `wera_agent/match/`.

## The tables

| Table | Scope | One row per | Notes |
|---|---|---|---|
| `companies` | Global, shared by every account | ATS board (`vendor`, `token`) | Fetched once however many accounts watch it. `source` says how it arrived (`discovery`, `manual`, `import`, `jobs`). Carries `enabled`, `matched_title`, `role_families`, `countries`, an industry tag (NACE section), health (`last_checked_at`, `last_status`, `last_job_count`, `consecutive_failures`). |
| `account_watches` | Per account | account × board | `pinned`, `added_on`, `source` (`discovery`, `match`, `manual`, `import`). |
| `postings` | Global | posting (`dedupe.key_for`) | The shared corpus (migration 0029, M32): the normalised job, its description in a column of its own, float16 title and text vectors, `first_seen`/`changed_at`/`closed_at`, a `content_hash`. `source_kind` is `ats` (filled by the crawler) or `feed` (the job-API harvest, M35). |
| `match_queue` | Global, one row per account | account | The matcher's work queue and each account's watermark in the corpus (migration 0030, M34). |

The first two are migration 0021 (30 Nov). The crawler's columns on `companies` (`next_due_at`, `lease_until`, `etag`, `last_modified`, `body_hash`, `change_rate`, `last_changed_at`) are 0029. `config/companies.yaml` is not the watchlist: it holds the watchlist's settings and an optional seed of hand-pinned boards.

| `config/companies.yaml` key | Default | Meaning |
|---|---|---|
| `watch_titles` | `[]` | Titles to find boards for; empty means the search profile's titles, so a new CV changes what is watched |
| `max_companies` | 60 | Discovered watches per account (hand-made watches don't count) |
| `discover_every_days` | 7 | How often discovery runs, platform-wide |
| `retire_after_failures` | 3 | Days of failed fetches before a board is switched off |
| `companies` | seed list | Entries with no `discovered_on`, or with `pinned: true`, become manual watches |

## Where boards come from

1. **Discovery** (ATS-05, `intake.run_discovery`). Rides the watchlist run when due. Its clock is a platform key (`atsDiscoveredAt`), so one pass serves every account. For each watch title it runs up to two Firecrawl searches restricted to the vendors' board domains — one over Greenhouse, Lever and Ashby, one over Recruitee, Personio, Workable, SmartRecruiters, Teamtailor, BambooHR, Pinpoint, Gem and Polymer (M33) — at 2 credits each, at most `discovery_max_queries` (16) a pass. Tokens are read from the result URLs (`sources/ats_tenants.py`), and **each board is confirmed by fetching its feed** before it is written. Discovery adds and refreshes rows and never deletes one.
2. **Saved jobs' apply links** (`company_import.adopt_saved`, after discovery). A job found by Google whose link names a Teamtailor or Workable board seeds that board, confirmed by a free fetch, at most 20 link-only boards a pass (`JOB_URL_LIMIT`). These rows have `source = jobs` and carry the job's title as `matched_title`.
3. **Hand-pinned boards** from `config/companies.yaml`, imported each pass as manual watches (`import_seed`). Never retired.
4. **`wera companies import`** restores boards from the file's git history, a backup or a scratch database (`source = import`).
5. **Discovery at scale** (M36, `services/board_discovery.py`). Platform passes, each scheduled pass **off by default** (`discovery.<pass>.enabled`) and each runnable by hand:
   - `wera discover saved` (05:00 UTC): the boards every account's open jobs and the corpus's feed postings name in their links, most-named first, at most `discovery.saved.max_fetches` (200) confirming fetches a pass. `board_from_url` reads all the vendors' links, skipping a locale segment.
   - `wera companies retag` (05:30 UTC): each board's `role_families` and `countries` from its own open postings, so adoption matches on what a board really hires for.
   - `wera discover gaps` (00:30 UTC): compares demand (titles × countries across accounts) with the corpus's open postings and sends Serper `site:` queries at the biggest gaps, capped at `discovery.gaps.serper_share` (10%) of the Serper day and never from the lookups' reserve.
   - `wera discover commoncrawl` (by hand only): reads the Common Crawl CDX index one polite request at a time (2 s apart, backing off on a 503).

   Every pass confirms a board with one fetch (it must answer, with jobs). A board that doesn't is recorded out of service and left alone for `discovery.retry_days` (14). A switched-off vendor's board is recorded, never fetched, watched or adopted.

After discovery, untagged companies get an industry in one batched `company.industry` call (up to 40). The tag is a label for grouping and a small ranking nudge, never a filter.

## Adoption: which boards an account watches

`companies.adopt` runs on every watchlist pass. It gives the account a watch (`source = match`) on every enabled board whose source is `discovery`, `jobs` or `import` (since M31; it was `discovery` only) and that fits the account: its `matched_title` is one of the account's watch titles, or its `role_families` overlap theirs. Newest boards first, up to `max_companies`. This is how a second account gets the boards the first account's search found, without a search of its own. Nothing one account does changes another's watches.

## The morning pass

The `morning-watchlist` job runs at 06:30 for each account with **Daily jobs** (`scheduledIntake`) on, one account at a time. **Search now** runs the same channel beside the board search.

For one account (`from_watchlist`):

1. Discovery, if due.
2. `import_seed` and `adopt`, then read the account's enabled watches (`companies.watched`).
3. **Fetch every board** with `ats_feeds.fetch_all`, one board at a time:
   - a board another account fetched in the last 20 hours is read from the Redis board cache (`ats:{vendor}:{token}`);
   - otherwise it is fetched, paced to one request a second per host through Redis (`wera-meter:pace:<host>`; a wait past 5 s goes ahead anyway);
   - each vendor has a breaker (`ats-<vendor>`): a 429 opens it, 3 failures in 60 s open it, and while it is open that vendor's boards are skipped, not counted as failures;
   - SmartRecruiters, BambooHR and Polymer lists have no descriptions, so each posting's detail is fetched, up to 25 per board on the watchlist (`DETAIL_LIMIT`). The crawler instead fetches details only for postings the corpus doesn't hold, up to 500 a read (`NEW_DETAIL_LIMIT`). SmartRecruiters is read page by page (100 at a time) to its `totalFound` (M33); a list cut short by a page cap is marked truncated and closes nothing.
4. Record each board's health (`record_feed`) and retire boards that keep failing (below).
5. Read the international organisations (`config/organisations.yaml`, [Sources](Sources.md#international-organisations)): each list entry is filtered first and only passing posts are read in full, at most 40 a run.
6. Normalise every posting (`normalise.from_feed`).

Then the **shared pass** (`intake._judge_and_finish`), together with the inbox's jobs when both ran:

| Step | What happens |
|---|---|
| Collapse | `dedupe.collapse` merges the same job seen twice. Since M31 it compares a job only with kept jobs of the same employer and city, so ~3,000 postings take about a second rather than ~62 s |
| Filter | `filters.apply` (MATCH-01) on every posting. A board carries every vacancy the employer has, so most are hidden — measured in October, 3,913 vacancies on 15 boards became 88 |
| Save | Kept **and hidden** jobs are saved as the account's own `jobs` rows, hidden ones with their reason (about 3,500 hidden rows per active account today) |
| Score | Up to `surface.max` (20), within the day's allowance. When the board search ran too, scoring waits for it, so the allowance isn't spent twice |
| Close | ATS-03: a saved job whose id has gone from a feed **that answered** is marked closed. A board that didn't answer closes nothing. An organisation's list counts every id it listed, read or not |
| Finish | Each channel's run row gets its counts, errors and status |

## Health and retirement

- `record_check` writes each fetch's result, from the watchlist and from the crawler alike. A success clears the failure run; a failure extends it, **at most once per UTC day** (M31). Before that, three accounts' morning runs retired a board that was down for an hour.
- `retire_after` switches off (`enabled = false`) boards with failures on `retire_after_failures` (3) separate days in a row.
- A board is never retired when it is hand-made (`manual`, `import`), or when any account pinned it or watches it by hand.
- A retired board comes back only when discovery confirms it with a live fetch. Switching an entry on in `companies.yaml` doesn't revive it.

## The 07:20 recheck sweep

`daily-recheck` (`graphs/recheck.py`) asks whether jobs WERA already saved still exist. It is not a channel and writes no run row; its figures go into `kv`. It is **free**: employers' own feeds and plain HTTP, never Firecrawl. It runs at most once every 20 hours (`MIN_HOURS_BETWEEN`), also at start-up when due, and only for accounts with Daily jobs on. "Recheck" on the Jobs screen runs it on demand.

Cheapest first:

1. **Feeds** (ATS-06): any job with an ATS identity, watched or not, is checked against its board — one fetch per board, at most `lifecycle.max_boards_per_sweep` (40). Absent from a feed that answered → closed; present → confirmed, with an exact date.
2. **HTTP** (SRCH-13): postings no feed speaks for, at most `lifecycle.max_http_checks` (150), committed in batches of 25. Only positive evidence closes a job: 404, 410, or a redirect that lost the job's identity. 401/403/405/429, 5xx and timeouts never close anything. A known closure phrase on a 200 only flags `likely_gone`. Himalayas jobs are asked at its status endpoint through the provider guard. LinkedIn and tracked links are never fetched.
3. **Archive** (NORM-07): non-watchlist jobs not confirmed for `lifecycle.archive_after_days` (30), measured on `max(lastSeen, lastConfirmedAt)`.

Two more checks run on demand (LIFE-05): opening a job's details checks it in the background (skipped if checked in the last 20 hours), and approving a pack checks it first, for 8 seconds at most; a definite "gone" refuses the approval with `JOB_CLOSED`.

What a card shows, computed on read (MATCH-10, LIFE-03/04): `open` (confirmed in the last 2 days), `unverified` (never asked), `unreachable` (asked, not confirmed), `gone` (closed); "possibly closed" after 7 days with no proof of life; "open 60+ days" for a standing advert.

## Matching the corpus (M34)

The per-account pass above re-fetches, re-collapses and re-filters every posting of every watched board, and stores the hidden ones too. The matcher replaces that with **fetch once, filter once, match many**. It is built and runs behind a switch:

| `matcher.mode` | What a watchlist pass does |
|---|---|
| `legacy` (**the default**) | The per-account pass above, unchanged |
| `shadow` | The per-account pass, and the matcher beside it: what it would have found is compared and logged (`kv` `matcherShadow`), and nothing it found is saved |
| `corpus` | No board is fetched for the account: its matches are read from the shared `postings` |

An account's own mode (`wera match mode --account <id> corpus`, kept in its `kv` as `matcherMode`) overrides the platform's, so one account can go first; `wera match mode --account <id> default` drops it again.

**A corpus pass** (`match/run.py`):

1. **Percolate** (`match/percolate.py`). The postings changed since the account's watermark (less `lag_seconds`, two minutes, so a late commit isn't skipped) are read in chunks, and their **distinct titles** are matched against every account's targets at once in numpy, with the filters' own rules: word subset, near miss, and title meaning from stored or cached vectors (a margin of `cosine_margin` below the filter's threshold), then place and age. The result is a **superset** of what the filters would keep.
2. **Judge.** `filters.apply` decides on that superset, unchanged, and the pass saves **only kept jobs and near misses** (`judge(keep_hidden=False)`), each with `jobs.posting_id`. Every other hidden posting stays in the corpus, where it already is.
3. **Close** jobs whose posting closed (a posting closes only after a complete snapshot of a board that answered).
4. **Move the watermark** only after all of that is saved; a failed pass reads the same postings again, which `upsert_jobs` makes harmless.

**Who runs it.** The 06:30 job **queues** corpus-mode accounts in `match_queue` instead of looping over them; `wera worker` threads claim them (`SKIP LOCKED`, `lease_seconds` 900) and match each again every `every_hours` (3), or sooner when new postings arrive (`new_postings_minutes`, 30). A failed pass retries after `retry_minutes` (5), doubling. A person's **Search now** and the morning pass read the matches inside the usual watchlist run (with its run row and log); the worker's passes between them are quiet. Between morning passes at most `refresh_scores` (8) new jobs are scored. A change of titles or places re-matches the whole corpus inside the save (`rematch`), which is cheap because the percolator reads titles, not jobs.

**Rolling it out.** `wera match compare --account <id>` measures recall on today's data: of the jobs the per-account path keeps or calls a near miss, the share the matcher's candidates hold. **The gate is ≥ 98%** before an account goes to `corpus`. It also reports how much of the account's saved watchlist jobs the corpus covers (a miss there means a board isn't crawled yet, not a matcher fault). `wera match status` shows accounts queued, due, leased and failing, and the last shadow comparison. Only ATS postings are matched (`matcher.source_kinds: [ats]`); harvested feed postings stay out of the watchlist.

## Where the per-account design hurts at scale

From the 8 Dec plan's diagnosis: every account re-parses, re-collapses, re-filters and stores every posting of its boards, hidden ones included; accounts run one at a time in the scheduler and boards one at a time in `fetch_all`; each account is capped at 60 watches; and SmartRecruiters and BambooHR read only part of each board. The M30 simulation put the serial 06:30 pass breaking at about 100 users and the 07:20 sweep at about 1,000.

## The corpus behind it (M32, M33)

The crawler (`wera crawler`, off unless `crawler.enabled`; `WERA_CRAWLER=1` in the container) keeps `postings` filled from every board in `companies`, for everyone at once. It is described in [Architecture](Architecture.md#processes-added-by-the-10k-user-plan) and [Runbooks](Runbooks.md#the-crawler-and-the-matcher-workers); in short:

- Due boards are claimed from Postgres with `FOR UPDATE SKIP LOCKED`, watched boards first, each held by a lease (`lease_seconds`, 600).
- Each read goes through the watchlist's own `ats_feeds.fetch_body` and `parse`, so every vendor works unchanged, paced by a Redis token bucket per host with per-vendor caps ([Caching and limits](Caching-and-limits.md#the-crawlers-rate-limiter)).
- Writes are minimal: an unchanged body (by hash) writes nothing, a posting is updated only when its content hash changes, and it is closed only after a complete snapshot.
- A board is read again every 2–48 hours (`crawler.refresh`), set by how often its reads find it changed.
- A separate loop embeds new postings and prunes postings closed more than `retain_closed_days` (30) ago. The nightly backup dumps `postings` as schema only: the corpus can be crawled again.

## Still to come

- **M37 — clean-up, in progress.** `wera jobs prune-hidden` (old hidden rows nobody needs: not near misses, untouched, unscored; counts unless `--apply`) and `wera jobs backfill-postings` (sets `posting_id` on saved jobs whose key is a corpus posting's) are being added now (see the [CLI reference](CLI-reference.md)); the 07:20 sweep reading `postings.closed_at` instead of fetching is still to come.
- The `ats:` board cache retires once every account reads the corpus — at 20,000 boards it would be gigabytes.

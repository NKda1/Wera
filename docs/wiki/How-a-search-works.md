# How a search works

A **board search** is the channel that looks for jobs across the open web, reviewed job boards and the job APIs. It is one pipeline (SPEC SRCH-20), the same whether a person pressed **Search now**, the schedule fired, or **Find more** asked for the next few:

1. **Plan** — the Strategist's queries for this CV and profile.
2. **Discover** — the job APIs first ("tier 0"), then Google through Serper a tier at a time; results are sorted, pages of results are hunted for posting links, and postings are queued in Redis.
3. **Harvest** — queued postings are read, free rungs first, and checked.
4. **Score** — what passed is filtered, saved and scored.

Stages 3–4 repeat until enough jobs are on the list; stage 2 sends the next tier only when the search is short. The code is `wera_agent/graphs/search_pipeline.py:run`.

## Starting a search

`POST /intake/run` (web: `/api/intake/run`) creates one `intake_runs` row per channel and returns their ids at once; the work runs in the background and the Jobs screen polls `GET /intake/runs/{id}`.

- **Search now** asks for the board search, the watchlist and the inbox. Only the channels turned on in the profile run (`NO_CHANNELS` otherwise).
- One run at a time per account: a second start answers `409 RUN_ACTIVE`.
- A person's click is refused when the weekly model budget is spent; a scheduled run records the refusal on its row instead, so tomorrow's still happens.
- The board search runs in the request's worker; the watchlist and inbox run beside it on their own thread. Their **fetch** runs alongside the search, but since 9 Dec (SPEC 3.58) their collapse, filters and save wait until the board search has finished (`board_done`): filtering ~14,000 watchlist postings in the same process had slowed the search's own work (267 lead texts took 27 s to embed). Their scoring waits too, so a job both found is saved once, scored once, and the day's scoring allowance is never handed out twice (SPEC 3.30). On SQLite the channels run one after another.
- **Cancel** (`POST /intake/runs/{id}/cancel`) is checked between steps.

## Progress and phases

Each run row carries `status` (`running`, `succeeded`, `partial`, `failed`), `phase`, `detail` (a sentence), `done`/`total`, `progress` (0–1), `stage_progress`, and a `log` of finished steps with their times. A board search's bar is shared between its stages by `search_progress` in `config/wera.yaml`:

| Stage | Phase reported | Share of the bar |
|---|---|---|
| Planning | `planning` | 8% |
| Job APIs | `apis` | 7% |
| Google tiers | `searching` | 30% |
| Reading and scoring | `harvesting`, `filtering`, `scoring` | 52% |
| Closing sweep | `closing` | what is left |

Feed channels report `discovering`, `feeds`, `collapsing`, `filtering`, `scoring`, `closing`. The run's log opens with what the search may still spend: "Google searches left today: N of M · lookups left: N of M · Firecrawl credits left this week: N of M".

A run that found jobs but couldn't score them all ends `partial`; one that fetched nothing and had errors ends `failed`.

## Stage 1: the plan

`Store.search_queries(refresh=True)` returns the plan, refreshing it first when the CV, profile or model changed.

- **The Strategist** (`nodes/strategist.py`, task `strategist.plan`, scoring tier, reasoning off) says, per target country, which reviewed boards serve this field and how local postings write the titles. One call per CV × profile; its ceiling grows with the number of countries. A plan that fails isn't asked for again for six hours, and the search goes on with queries built from the CV and profile alone.
- **The queries are built in code**, not by the model (`strategist.queries`), and stored on the plan:

| Tier | What it asks |
|---|---|
| 0 | The job APIs, by title and place (see below) |
| 1 | The top three titles as an open Google search in each ticked country, at its first place |
| 2 | The rest of each country's places, the top titles with the CV's top skills, the remaining titles, then one reviewed board per country and title (`site:` and, where a board's postings sit under one path, `inurl:`) |
| 3 | The titles as each country's boards write them, in the local language |
| 4 | Page 2 of tier 1, only for queries whose page 1 was rich in postings |

- Each query is written the way a person asks: `"Software Engineer" graduate job in London` — the title as a phrase, the level when every level wanted is early-career, one city per query, with `gl`/`hl` set. Every open query carries `-site:linkedin.com`.
- **Robots first (SRCH-30).** Each board the search would ask, and each host in `unreadable_hint`, is asked at its posting path. A host that refuses WERA loses its `site:` queries, and open queries add `-site:` for up to 8 such hosts. Verdicts are kept in Redis for 7 days.
- **Rotation (SRCH-20).** Each planned query carries up to 6 other phrasings (`rotation.variants`). What a pool sent is remembered in Redis (`wera:asked:<pool>`, 7 days); a query sent in the last 3 days isn't sent again — its next page goes instead (up to page 3) while it keeps finding postings, else its next phrasing. The planning log line says how far the search departs from the plan.

## Stage 2a: tier 0, the job APIs

`strategist.discover_feeds` asks every API that applies — key set, `terms_reviewed_on` set, a ticked country it covers, the person present for Careerjet, remote allowed for Himalayas — concurrently and through the provider guard. The plan's titles go out, never CV text.

- **Full-text APIs** (Reed, USAJOBS, ReliefWeb, Himalayas, Arbeitnow) give the posting itself; it is queued as `Target(source="feed")` and read from the API, never from its page.
- **Snippet APIs** (Adzuna, Careerjet, Jooble) give a title, company and a few lines behind a tracked link that is **never requested**. A lead's original is looked for with one Serper search (a **lookup**); found, the original page is queued.
- Every lead joins one pool ranked by CV similarity (`prefilter.lead_ranker`), after the free rules (excluded words, seniority, the title rule). Copies of one job across APIs are one lead (`dedupe.same_posting_key`). Leads dropped only for their title are kept as **near misses** for Upskills.
- **A refusal stops an API for everyone.** A job API that answers 401 or 403 opens its breaker for an hour (`feeds.REFUSED_SECONDS`), for every search, not just this one. Careerjet's unregistered address had answered 403 to every call.
- **Shared and pre-warmed answers.** Each API's answer is shared for a day under a key folded for case and whitespace (M31), and when `harvest.prewarm` is on the most-asked questions across accounts were already asked at 04:30 UTC, so most tier-0 calls are cache hits ([Caching and limits](Caching-and-limits.md#1-shared-answers)). Himalayas and Arbeitnow judge a posting's age by the search's own clock.
- **One lookup allowance per search** (`lookups_per_search`, 25), on its own Serper client that may use the day's lookups reserve. The job APIs take at most two-thirds of it (`strategist.API_SHARE`), only for leads at Good match (0.72) or better, each ticked country's floor first. Leads past the allowance, under the bar, or with no original found are saved as **previews** (status `preview`).

Details per API: [Sources](Sources.md#job-apis).

## Stage 2b: tiers 1–4 through Serper

- Each tier's queries go through `sources/serper.py` and the provider guard (shared answers, one caller per query, breaker, daily meter). A search sends at most `max_serper_queries` (50), plus its lookups.
- **Every result is sorted before anything reads it** (`sources/postings.py`, SRCH-21): `posting`, `listing`, `closed` or `other`, from the URL's shape — an employer ATS URL, the board's `posting_pattern` from `config/sites.yaml`, or a generic id-in-path rule. Search, category, company and blog pages are never postings.
- **Listings are hunted** (`sources/hunt.py`, SRCH-22): plain HTTP with robots.txt asked, up to 50 posting links a listing and its next pages (2 at most). Only a page that answered 200 with no posting links (a JavaScript shell) is rendered by Firecrawl's links-only scrape (1 credit, at most 30 a search). A host that refuses (401/403/429/503 or a bot check) is left alone for the rest of the search. At most 40 listings a search, 4 hosts at once.
- An aggregator's copy of a job (bebee, jobleads, Indeed…) is traced to the employer's posting with a lookup from the same allowance.
- Postings are queued in Redis under the plan's key (`targets.TargetQueue`), in a pool shared by industry and level and ranked against each reader's CV. A posting the person already has, one on a declined board, a LinkedIn page, or one whose title the profile excludes is never queued. Rejections are remembered for 7 days.
- **When Serper's day is spent or its breaker is open**, Firecrawl's search stands in, at most `source_share.firecrawl_searches` (6) a search, inside the run's credit cap.

## Stage 3: reading a posting

**Which postings are read** (`targets.Balance`): first each ticked country under its floor (about `surface.max ÷ countries`); then each source under its floor (`floor_share` 0.5 of the reads shared evenly between sources with leads — Google counts as one source, each job API as its own); then the best match from anywhere. No ceilings. The reading log line names any country or source that ran dry.

**How** (`sources/harvest.py`, three readers at once, in batches of six) — the read ladder, cheapest first (`sources/extract.py`, then `firecrawl_search.scrape_card`):

| Rung | Cost |
|---|---|
| The employer's own ATS JSON (Greenhouse, Lever, Ashby posting URLs) | free |
| JSON-LD `JobPosting` over plain HTTP | free |
| The same after a headless-browser render (optional `browser` extra) | free |
| `job.normalise` on the fast tier, from the page text | about $0.0002 |
| A Firecrawl JSON scrape | 5 credits, inside `max_pages` and `max_credits_per_run` |

What is stored as the description is always the posting's own text. **Checks before saving** (SRCH-23): a posting URL; not LinkedIn, a declined board or robots-disallowed; not a listing, closed, a 404 or a redirect to search; a title and a company; at least 200 characters of description; not older than 21 days (an undated posting is kept). A posting a cap left unread goes back to the front of the queue.

## Stage 4: filters and scoring

`intake.judge(only_these=True)` takes the jobs just read:

1. **Hard filters** (`domain/filters.py`, MATCH-01), free and before any model, in this order: a paid-scheme or visa advert; an excluded word in the title; a grade or seniority above the profile; a title that isn't one of the target titles (a title close to them is a **near miss**: "Close to your titles, but not one of them"); a place outside the profile's countries and cities (or one WERA couldn't place); posted outside the recency window (21 days at most). A filtered job is **hidden with its reason, not deleted**.
2. **Save** (`Store.upsert_jobs`): kept and hidden jobs alike, merged with any copy already saved (NORM-05/06).
3. **Score** within the day's allowance: `fit.score`, or `fit.rough` for a job judged on a summary, with `keywords.extract` beside each on its own `extract` tier (gemini-2.5-flash-lite since 9 Dec; it had been the call every scored job waited on). Six at a time. See [Scoring](Scoring.md).
4. **The fit bar** (`surface.min_fit`, 4): a job scored under it is hidden with its score as the reason; only jobs at 4 or more count towards the search's target.

## How many jobs a search surfaces

`surface: {min: 8, max: 20}`. Reading and scoring alternate until 20 jobs are on the list. If the queue runs dry under 8, the next tier is sent. With every tier sent and still under 8, a **short search reads its best previews** in full, 8 at a time and at most 24 (`PREVIEW_ROUND`, `PREVIEW_READS`), using lookups from the allowance and scoring each round. A snippet source still under its floor with nothing readable left has its Good leads scored on their summary, rough-only (SPEC 3.33).

It never pads with weak results. When it stops short it names why: the Serper limit, the week's Firecrawl credits, the day's scoring limit, or no searches left in the plan. At the end, hunted links the search queued and didn't read are saved as previews, and near misses are read on their own thread for Upskills (UPSK-06), followed by one `upskills.analyse` call. `near_misses.from_saved` chooses among saved hidden jobs from their light fields and reads only the newest 300 whole (`SAVED_LIMIT`); it used to read every hidden job's description (19.8 s).

## Find more and previews

- **Find more** (`POST /intake/score-more`) first scores jobs already saved and unscored (no network), then reads the queue, then sends tiers not yet sent today, then reads previews. With nothing left it answers `SEARCH_USED_UP`, pointing at the near misses.
- **Previews** are leads the search kept rather than read: never scored, not on the shortlist, labelled **Strong** (≥ 0.80), **Good** (≥ 0.72) or **Possible** by CV similarity — never with a number. "Read the full ad" (`POST /jobs/{id}/read`) does one lookup, the read ladder with at most one paid scrape, then one `fit.score` that counts towards the day. "Read the best 5/10/20" or "Read selected" runs a `read_previews` run (`graphs/preview_reads.py`). Previews outside the person's places are kept and tagged when `show_previews_outside_places` is on.

## Caps that bound one search

| Cap | Config | Default |
|---|---|---|
| Serper queries a search | `max_serper_queries` | 50 |
| Lookups a search | `lookups_per_search` | 25 |
| Firecrawl credits a run | `max_credits_per_run` | 150 |
| Firecrawl credits over 7 days | `max_credits_per_week` | 600 |
| Paid page reads a run | `max_pages` | 10 |
| Firecrawl stand-in searches | `source_share.firecrawl_searches` | 6 |
| Jobs scored in any 24 h | `max_scored_per_day` | 100 |
| Jobs on the list per search | `surface.min` / `surface.max` | 8 / 20 |

Platform-wide meters (Serper's and Firecrawl's day, each job API's day) sit above these: [Caching and limits](Caching-and-limits.md).

## Where the time goes

Measured on run-393 (9 Dec, 244 s, beside a watchlist of ~14,000 postings and 11,207 hidden job rows; SPEC 3.58), and what was fixed:

| Cost | Was | Fix |
|---|---|---|
| Reading every job's JSON to know what is already saved (`Store.known_apply_urls`, `_fit_hidden_rows`, `company_import._open_jobs`) | 7.7 s and 3.6 s a search | Read from `jobs.brief`, the generated light copy, on Postgres (`db.light.light_field`) |
| Near misses read with their descriptions | 19.8 s | Chosen from light fields, newest 300 read whole |
| The watchlist's filters in the same process | 27 s to embed 267 lead texts | Its collapse, filters and save wait for `board_done` |
| `keywords.extract` on qwen3.7-flash (Alibaba only) | p50 3.1 s, p95 7.1 s per scored job | Its own `extract` tier on gemini-2.5-flash-lite ([Scoring](Scoring.md#keywords-and-the-extract-tier)) |
| Collapsing ~3,000 watchlist postings | 62 s, O(n²) | Compared only within employer and city (M31) |
| Provider guard round trips to Upstash | a miss 6 commands, a hit 2 | 3 and 1 (M35) |

`uv run python -m wera_agent.evaluate search-latency` re-measures; see [Evals](Evals.md#search-latency).

## Coming: corpus-first search

Not built yet. **M35's second part** puts board search behind `search.corpus_first` (off by default once it lands): tier 0 reads the account's corpus matches first (the [matcher](The-watchlist.md#matching-the-corpus-m34) over the shared `postings`, including harvested feed postings), and the job APIs, Serper and Firecrawl only top up when the account has fewer than `surface.min`. Adzuna, Careerjet and Jooble stay out of the corpus (pay-per-click, or the person's IP), cache only. Until then the bulk harvest and the pre-warm already help a search: the harvest's Arbeitnow pages and the pre-warmed questions are answered from the shared cache.

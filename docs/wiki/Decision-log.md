# Decision log

The major decisions behind WERA as it is, distilled from the change log at the end of `WERA system/SPEC.md` (§14), newest first. One line each; the SPEC row has the measurements and the reasoning. Requirement ids point into the SPEC.

## 10k-user plan decisions (8 Dec)

Taken with the owner when the plan "Fetch once, filter once, match many" was approved. Each milestone's SPEC row (3.55 onwards, below) records what shipped.

- The repo wiki lives in the repo, at `docs/wiki/`.
- Add the documented keyless ATS vendors, and the undocumented ones only behind switches with a terms-reviewed date.
- Stay host-neutral: the existing Dockerfile's processes, Supabase Postgres, Upstash Redis, no new infrastructure.
- Accounts store **only kept jobs and near misses**; hidden postings live once, in the shared corpus.
- The model budget per account is $1.50 a week.
- Every new path ships **off by default** and in shadow first: the crawler (`crawler.enabled`), the matcher (`matcher.mode: legacy`, switched per account only after `wera match compare` shows ≥ 98% recall), the harvest and pre-warm (`harvest.enabled`), and each discovery pass (`discovery.<pass>.enabled`).
- New ATS vendors go into the crawler and the shared table, so per-account work never grows with them.

## SPEC change log

| Version | Date | Decision |
|---|---|---|
| 3.65 | 14 Dec | Removed The Muse (Cloudflare refused every server call) and the Workday, Rippling, Breezy and Manatal employer-board readers (their terms don't allow commercial use); organisations' Workday sites stay. Careerjet asks for 50 a page (`pagesize`; v4 ignored `page_size`). Reed and USAJOBS get daily caps |
| 3.62 | 13 Dec | Discovery at scale (M36): four passes fill `companies` — `discover saved` (every account's and feed posting's links), `companies retag`, `discover gaps` (Serper `site:` at coverage gaps, ≤ 10% of the Serper day), `discover commoncrawl` (by hand); each board confirmed by one fetch, failures left alone 14 days; scheduled passes off by default |
| 3.61 | 13 Dec | Job APIs harvested in bulk into the corpus (Himalayas, Arbeitnow, Reed, USAJOBS; never Adzuna, Careerjet, Jooble) and the most-asked questions pre-warmed nightly, both off by default; the provider guard's Redis commands cut (miss 6 → 3, hit 2 → 1) and a lock-release race fixed |
| 3.60 | 13 Dec | The watchlist can match the corpus (M34): a percolator over every account's targets, `filters.apply` unchanged on its superset, only kept jobs and near misses saved; `matcher.mode` legacy/shadow/corpus per account; `match_queue` and `wera worker`; gate ≥ 98% recall in `wera match compare` |
| 3.59 | 9 Dec | A repo wiki in `docs/wiki/`, written from the code; where the README disagrees, the wiki follows the code |
| 3.58 | 9 Dec | Faster searches: light-field reads from `jobs.brief`, near misses chosen from light fields, the watchlist's filtering waits for the board search, `keywords.extract` on its own `extract` tier (gemini-2.5-flash-lite), a 401/403 opens a job API's breaker for an hour |
| 3.57 | 9 Dec | More boards, all of every board (M33): SmartRecruiters paged to the end, details only for postings new to the caller; Pinpoint, Gem, Polymer added; Workday, Rippling, Breezy, Manatal only behind `ats_vendors` with a terms date |
| 3.56 | 9 Dec | A shared `postings` corpus and a board crawler, in shadow (M32): `SKIP LOCKED` claims, a Redis token bucket per host with vendor caps and AIMD, minimal writes, refresh every 2–48 h by change rate; off by default |
| 3.55 | 8 Dec | M31 quick wins: collapse bucketed by employer and city; job-API cache keys casefolded; locks released by compare-and-delete; a platform Firecrawl meter; monthly provider budgets (Serper 50k, Firecrawl 5k); crawl cache 20,000 entries; boards from saved jobs adoptable; retirement counts failures once a day; weekly budget $5 → $1.50, capped when hosted |
| 3.54 | 8 Dec | Simulate before scaling: a Monte Carlo of 100–10,000 users finds Serper breaking at ~10 users, Firecrawl ~15, Adzuna/Careerjet ~50, the serial watchlist ~100 |
| 3.53 | 8 Dec | Measure the master letter: `evaluate letters-master` times letters from the CV against letters adapted from the person's own |
| 3.52 | 8 Dec | `fit.score` routed to chosen OpenRouter hosts, with shorter replies and a 1,200-token ceiling; rough-only jobs scored by `fit.rough` on the fast tier; a two-stage flash screen measured and rejected |
| 3.51 | 7 Dec | A "where" change saves in seconds: hidden jobs re-filtered from a light copy of each row (migration 0028's generated `brief` column) with batched embeddings |
| 3.50 | 7 Dec | Upgrade CV: the person writes a paragraph, a model proposes bullets held to it, nothing saves until the person does |
| 3.49 | 7 Dec | A CV save re-scores everything it affects within the limits; CV strength counts only current scores; profile skills reach queries; model names leave the UI |
| 3.48 | 6 Dec | A tailored CV mirrors the master (every role and project, in order); letters are adapted from the person's master cover letter |
| 3.47 | 6 Dec | A CV is parsed as written (seasons, brackets, wrapped bullets, skill groups); approving a summary-only job drafts after one lookup instead of asking for the ad |
| 3.46 | 2 Dec | Pool threads carry the account (`tenancy.carried`); orphaned runs are settled at start-up; the id counter is never reset by a re-seed |
| 3.45 | 1 Dec | CV import finds skills on every kind of CV (headings and footers read correctly) |
| 3.44 | 1 Dec | **Supabase is the database**: Alembic builds it, RLS on with no policy and the API roles revoked at every start; telemetry never goes there; sign-in links work across devices |
| 3.43 | 1 Dec | The Job Type QA comes first in onboarding (family, contract, level, work mode, industries, countries), every question skippable |
| 3.42 | 28 Nov | Release blockers before accounts: a new CV keeps jobs and re-scores unless the person starts fresh; `reset_on_cv_upload` removed |
| 3.41 | 28 Nov | Regenerate redrafts a pack with no graph thread step by step; e2e journeys fixed |
| 3.40 | 23 Nov | A calmer Upskills "Where to start"; a quick way to the bottom of the Jobs board |
| 3.39 | 23 Nov | The Master CV editor: collapsible sections, a live RenderCV preview, how the CV performs |
| 3.38 | 23 Nov | The tracker fits the page, with dates, actions and drag |
| 3.37 | 23 Nov | Upskills leads with a written summary of where to start, every number held to code's |
| 3.36 | 23 Nov | No pack from a 500-character summary without the person's say; packs record `fromSummary` (G1-09, G2-06) |
| 3.35 | 23 Nov | Web and agent kept in step in development: the agent reports its code fingerprint (SET-08) |
| 3.34 | 23 Nov | Previews read in bulk as a run; previews outside the person's places kept and tagged, by their choice |
| 3.33 | 23 Nov | A snippet source's floor made up on its summary, rough-only; 25 lookups a search |
| 3.32 | 23 Nov | Each source gets a floor of a search's reads, then best match, no ceilings; Serper's day keeps a reserve for lookups |
| 3.31 | 22 Nov | Live checks of the Upskills analyst, the optimiser and the latency work, and the fixes they led to |
| 3.30 | 22 Nov | Search latency: channels finish on their own, embeddings cached in Redis, Arbeitnow matched cheaply, scoring six at a time, a latency eval |
| 3.29 | 22 Nov | The CV-for-ATS optimiser on redrafts, every rewrite checked in code (ATSC-10) |
| 3.28 | 22 Nov | The Upskills analyst labels gaps in one cheap call; counts stay in code (UPSK-08) |
| 3.27 | 22 Nov | Arbeitnow, The Muse and Jooble added as job APIs, gated on reviewed terms |
| 3.26 | 22 Nov | Himalayas added, its terms kept in code; the daily scoring limit raised to 100 |
| 3.25 | 22 Nov | Upskills follows each search through a report version fingerprint |
| 3.24 | 22 Nov | What a search reads, it found (counts and New tags follow reads); logs count jobs as jobs; country floors for lookups |
| 3.23 | 22 Nov | A board or agency is never shown as the employer (NORM-04) |
| 3.22 | 22 Nov | Hunted links become previews; a short search reads its previews; one lookup allowance per search |
| 3.21 | 21 Nov | A second search asks something new (rotation), every results page is hunted, no passing lead is lost (previews) |
| 3.20 | 21 Nov | Role families: who asks for a skill (UPSK-07) |
| 3.19 | 21 Nov | Near misses read on their own thread after a search; paid-scheme and visa adverts filtered |
| 3.18 | 20 Nov | Upskills charts filter the page; poor matches teach most |
| 3.17 | 20 Nov | An agency's repost is shown under its employer; finance recruiters counted as agencies |
| 3.16 | 20 Nov | A clearer ATS score with the job ad beside the CV (adapted from resume-matcher, Apache-2.0) |
| 3.15 | 20 Nov | Letters written paragraph by paragraph from a plan made in code (LTR-01/02) |
| 3.14 | 20 Nov | Near misses feed Upskills (`job_signals`); a search reads more |
| 3.13 | 20 Nov | Degrees judged against the CV in code, never listed as skills (UPSK-05) |
| 3.12 | 19 Nov | The fit bar: jobs under 4 hidden with their score; discarding a pack is a decision |
| 3.11 | 18 Nov | The company brief, every item held to its source (LTR-07) |
| 3.10 | 18 Nov | Job descriptions laid out in code, never rewritten; a summary on click (G1-07/08) |
| 3.9 | 18 Nov | The CV PDF rendered by RenderCV in the agent; the pack's CV is an editable file (EXP-04) |
| 3.8 | 18 Nov | A search balances itself by country; a shared pool by industry and level; daily limit 70 |
| 3.7 | 18 Nov | A CV edit never deletes anything; scores keyed on what the scorer reads, not the CV version |
| 3.6 | 17 Nov | Europe and North America only for now, searched evenly, best matches first |
| 3.5 | 17 Nov | The Strategist plans without thinking; a failed plan isn't retried for six hours; a search you can follow |
| 3.4 | 16 Nov | International organisations' own vacancy systems, and ReliefWeb (SRCH-34/35) |
| 3.3 | 16 Nov | Places read to their country with a GeoNames gazetteer; location left out of the fit score |
| 3.2 | 15 Nov | OpenRouter's own record of every call archived beside `llm_calls` (OBS-06) |
| 3.1 | 15 Nov | "Where" leads the profile; a spent OpenRouter key named as such (`LLM_KEY_LIMIT`) |
| 3.0 | 15 Nov | WERA learns from decisions: reasons coded, ranking nudged by at most a point, profile suggestions the person accepts (MATCH-11/12/13) |
| 2.9 | 15 Nov | The request loop no longer freezes behind busy threads; letters always open with an introduction |
| 2.8 | 14 Nov | Design system v0.2 and a dark mode |
| 2.7 | 14 Nov | Getting rid of stale jobs: closing dates, proof of life, evergreen, check before acting (LIFE-02…05) |
| 2.6 | 14 Nov | Daily checks off by default: a background run had spent the day's scoring (SCH-05) |
| 2.5 | 14 Nov | Upskills: what the jobs ask for that the CV doesn't show |
| 2.4 | 14 Nov | An ATS score that says where the points go (ATSC-07) |
| 2.3 | 14 Nov | A CV keeps its summary; a letter opens with the applicant |
| 2.2 | 14 Nov | `fit.score` without reasoning (more agreement, a quarter of the cost); scoring in parallel; keywords reused |
| 2.1 | 13 Nov | One job, one row across sites; originals that are really originals |
| 2.0 | 13 Nov | Four job APIs asked before Serper; tracked links never fetched (SRCH-31/32) |
| 1.9 | 13 Nov | Many searches, one call: the provider guard in Redis (SRCH-33) |
| 1.8 | 13 Nov | robots.txt read as RFC 9309 says; a search leaves out what it can't read (SRCH-30) |
| 1.7 | 12 Nov | Letters that come back whole: four paragraphs with budgets, one soft retry |
| 1.6 | 12 Nov | Telemetry kept in Postgres past Logfire's 30 days, and an analytics schema (OBS-01…04) |
| 1.5 | 12 Nov | **WERA moves to Postgres**; SQLite only for the unit tests (REL-04/05) |
| 1.4 | 11 Nov | The Harvester reads the queue; a search stops at 8–12 jobs (SRCH-20/26) |
| 1.3 | 11 Nov | Discovery through Serper into a Redis queue, queries built from the CV in code (SRCH-28/29) |
| 1.2 | 11 Nov | The search pipeline: URLs classified before anything reads them (SRCH-20…27) |
| 1.1 | 26 Oct | The truncation retry scales the thinking allowance as well as the ceiling |
| 1.0 | 26 Oct | The writing tier measured (`wera eval --packs`); every model call a span |
| 0.9 | 25 Oct | A run reports its phase and progress (migration 0005) |
| 0.8 | 24 Oct | A half-drafted pack is a state, not corruption |
| 0.7 | 24 Oct | A job may have no score, and every read path expects it (MATCH-09) |
| 0.6 | 24 Oct | A CV is parsed in code before a model sees it (CV-09) |
| 0.5 | 23 Oct | Urgency grouping from the same table as freshness; "no date" is its own group (MATCH-07/08) |
| 0.4 | 21 Oct | The watchlist maintains itself, and the title filter makes it affordable (ATS-05) |
| 0.3 | 20 Oct | CV upload read into a proposal the person confirms (CV-03) |
| 0.2 | 20 Oct | Phase 2 built: Pydantic is canonical, TypeScript generated from it (SCH-03) |
| 0.1 | 14 Oct | First draft of the spec; Gate 1 decisions logged from Phase 1 |

## Standing decisions older than the change log

From `WERA system/ARCHITECTURE.md` §1 and §3.5, and unchanged since: a human approves every shortlist and document; tailoring only selects and cites the master CV; no auto-submit, no Workday form-filling, no LinkedIn scraping or automation, no acting on email content; secrets never reach the browser, the repo or a log; demo mode works with zero keys; sanctioned sources (public ATS APIs) before scraping; AGPL-3.0.

# Glossary

WERA's own words, as the code and the SPEC use them. Requirement ids (`SRCH-26`) point into `WERA system/SPEC.md`. Terms marked *(coming)* belong to the 10k-user plan and aren't live yet.

| Term | Meaning |
|---|---|
| **Account** | One person's data. Every per-account row carries a `user_id`; the account in context scopes every query (`tenancy.py`, `db/session.py:ACCOUNT_OWNED`). Self-hosted WERA has one, `local` |
| **Admin** | An account whose email is in `ADMIN_EMAILS`. May clear jobs and raise its own weekly budget above the platform cap |
| **Adopt** | Giving an account a watch on a shared board that fits its titles or role families (`companies.adopt`) |
| **Agency / intermediary** | A recruiter or board posting for an employer. Never shown as the employer: the job says `employer_named: false`, "Employer not named (via …)" (NORM-04) |
| **Aggregator** | A site that copies other sites' jobs (bebee, jobleads, Indeed…; `dedupe.AGGREGATORS`). Its copy is traced to the employer's original with a lookup |
| **Allowance** | What a search may still spend: Google searches, lookups, Firecrawl credits. Printed at the top of each run's log |
| **ATS** | An employer's applicant tracking system (Greenhouse, Lever, Ashby…). Its public job board is the best source there is |
| **Board** | Either an **ATS board** (one employer's feed, a row in `companies`, keyed `vendor:token`) or a **job board** (a site in `config/sites.yaml` searched with `site:` queries). The pages say which |
| **Board search** | The channel that searches the open web, reviewed job boards and the job APIs: the search pipeline (SRCH-20) |
| **Breaker** | A per-provider switch in Redis that stops every caller asking a failing provider for a minute (SRCH-33) |
| **Channel** | One way jobs arrive: `board_search`, `email_alert` (the alert inbox), `watchlist`, `manual` (pasted). Each run of a channel is an `intake_runs` row |
| **Citation guard** | The check that every written line is carried by the master-CV lines it cites; a failing line is repaired once, then dropped (§8.5, `domain/guard.py`) |
| **Claim check** | A model call (`guard.claims`) that lists what a letter paragraph says about the applicant its cited lines don't carry |
| **Collapse** | Merging sightings of the same job before anything is scored (`dedupe.collapse`, NORM-05/06) |
| **Composed line** | A CV line WERA's code allowed to differ from the master: the generated profile (TAIL-07) or an optimiser rewrite (ATSC-10). Still held to its citations |
| **AIMD** | Additive increase, multiplicative decrease: the crawler halves a host's rate on a 429 or 5xx and adds a tenth back per success (`crawler/ratelimit.py`) |
| **Corpus** | The shared `postings` table (M32): every known board's postings, kept by the crawler, plus the job APIs' harvested feed postings. Global, one row per posting |
| **Corpus-first search** *(coming, M35)* | A board search that reads the account's corpus matches before asking any provider, behind `search.corpus_first` |
| **Crawler** | The `wera crawler` process (M32, off by default) that keeps the corpus fresh at a polite rate per host |
| **Daily limit** | At most `max_scored_per_day` (100) jobs scored in any 24 hours per account (MATCH-05) |
| **Daily jobs** | The Settings switch (`scheduledIntake`) for the 06:30 watchlist, the inbox every 3 hours and the 07:20 sweep. Off by default (SCH-05) |
| **Demo mode** | `WERA_DEMO_MODE=true`: fixtures, deterministic model responders, no network, its own database. For running the UI, not for verifying behaviour |
| **Discovery** | **Board discovery** (ATS-05): weekly Firecrawl searches that find employers' ATS boards for the watch titles, and since M36 the platform passes `saved`, `gaps` and `commoncrawl` (plus `retag`). **Site discovery** (SRCH-12): proposing new job boards for a person to review |
| **Evergreen** | A job open 60 days or more: labelled as a possible standing advert, not hidden (LIFE-04) |
| **Extract tier** | The model tier of `keywords.extract` alone (`models.extract`, gemini-2.5-flash-lite), split from the fast tier on 9 Dec because every scored job waited on it |
| **Feed posting** | A job API's posting harvested into the corpus (`source_kind = feed`); closes at its closing date or after 21 days |
| **Find more** | Score what is saved and unscored, then read the queue, then send unsent tiers, then read previews (`/intake/score-more`) |
| **Fit bar** | `surface.min_fit` (4). A job scored under it is hidden with its score; only jobs at or above it count towards a search's target |
| **Fit report / fit score** | Four model sub-scores (core, adjacent, experience, eligibility) with quoted evidence, plus freshness from the date; the total is computed in code (MATCH-04) |
| **Floor** | A soft minimum share of a search's reads: each ticked country's, then each source's. No ceilings (SRCH-26) |
| **Full text / snippet API** | A job API that gives the posting itself (Reed, Himalayas…) versus one that gives a few lines behind a tracked link (Adzuna, Careerjet, Jooble) |
| **Gate 1 / Gate 2** | The two human approvals: a job for drafting, then the drafted pack. LangGraph `interrupt()` calls that survive a restart |
| **Switched-off vendor** | An ATS vendor whose `ats_vendors.<vendor>` says `enabled: false`. Its boards are recorded, never fetched, watched or adopted. A vendor WERA has no reader for (Workday, Rippling, Breezy and Manatal employer boards, removed 14 Dec) is never read |
| **Harvest (bulk)** | `wera harvest` (M35): job APIs read in bulk into the corpus once a day. Not the Harvester |
| **Harvester** | Stage 3 of the search: reads queued postings, free rungs first, and checks them (`sources/harvest.py`) |
| **Hidden** | A job a hard filter or the fit bar kept off the list. Saved with its reason, never deleted; the person can unhide it |
| **Hunter** | Reads a search's results and category pages for their posting links (`sources/hunt.py`, SRCH-22) |
| **Intake run** | One run of one channel, with its progress, phases, counts, errors and log (`intake_runs`) |
| **Lead** | One result from a job API, before anything is read |
| **Lease** | How long a claimed board (crawler) or account (matcher worker) is held before another worker may take it |
| **Listing** | A page of several jobs (results, a category). Hunted for links, never saved as a job (SRCH-21/22) |
| **Liveness** | Whether WERA believes a posting is open, on what evidence: `open`, `unverified` (never asked), `unreachable`, `gone` (MATCH-10) |
| **Lookup** | One Serper search for where an employer posted a job: a snippet lead's original, an aggregator's copy, a preview read. Each search has `lookups_per_search` (25), and the Serper day keeps a reserve for them |
| **Master CV** | The person's own CV, structured, with a stable id on every bullet. The source of truth for everything WERA writes |
| **Master cover letter** | The person's own letter, saved once; every pack's letter is adapted from it (`letter.adapt`) |
| **Matcher / percolator** | M34: matches new corpus postings' distinct titles against every account's targets at once (a superset), then runs each account's `filters.apply` on the candidates and saves only kept jobs and near misses (`wera_agent/match/`) |
| **Matcher mode** | `legacy` (the default: per-account board fetching), `shadow` (both, saving nothing from the matcher) or `corpus` (matches read from the corpus); `matcher.mode` with a per-account override |
| **Meter** | A provider's count of calls in a UTC day, shared by every process (`wera-meter:used:…`) |
| **Near miss** | A job hidden only because its title isn't one of the target titles but is close ("Close to your titles, but not one of them"). Listed first among hidden jobs, and its keywords feed Upskills (MATCH-01, UPSK-06) |
| **Original** | The employer's own posting of a job found as a lead or a copy |
| **Pack** | The documents for one application: tailored CV, cover letter, ATS report, answer pack |
| **Plan** | The Strategist's target matrix and the search's queries, made once per CV × profile × model |
| **Pool** | The ranked set of queued postings, shared by an industry and level, read best match first against each reader's CV |
| **Possibly closed** | A job nothing has shown open for 7 days: off the main list until something confirms it (LIFE-03) |
| **Posting** | A URL classified as one job's ad (SRCH-21). Only postings are read |
| **Pre-warm** | `wera prewarm` (M35): the most-asked job-API questions across accounts asked once each at night, so the day's searches find them shared |
| **Preview** | A job saved from a lead or link without being read or scored (status `preview`). Labelled Strong (≥ 0.80), Good (≥ 0.72) or Possible by CV similarity, never by a number |
| **Profile** | The search profile: titles, skills, countries, cities, levels, exclusions, recency. Generated from the CV and edited by the person; it drives every search |
| **Provider guard** | Redis in front of every paid or rate-limited provider: shared answers, one caller per question, breaker, meter (`sources/provider_guard.py`) |
| **Retire** | Switching off a board that failed on 3 separate days (`companies.enabled = false`). Hand-made and pinned boards never retire |
| **Role family** | A job's kind from its title: software, data, quantitative, finance, legal… (`domain/role_family.py`, UPSK-07) |
| **Rotation** | Sending each planned query's next phrasing or page when it was asked lately, so a second search asks something new |
| **Rough-only** | A score made on less than the ad (a summary or nothing). Capped at 6.5 and scored by `fit.rough` on the fast tier |
| **Rubric** | The scoring prompt's version (`fit.RUBRIC`). Bumping it makes every stored score stale |
| **Shadow** | Running a new path beside the old one and comparing, without saving anything from the new one (the matcher's `shadow` mode, the crawler before M34) |
| **Shared answer** | A provider's reply kept in Redis keyed on the question alone, so many people asking it pay once |
| **Strategist** | Stages 1–2 of the search: plans the queries and discovers postings (`nodes/strategist.py`) |
| **Surface** | How many jobs one search puts on the list: `surface.min` 8, `surface.max` 20 |
| **Terms gate** | `terms_reviewed_on`: the date a person read a source's terms and robots.txt. Until it is set the source is never called. No code sets it |
| **Tier** | A group of a search's queries: 0 the job APIs, 1 top titles on the open web, 2 the profile at length and the reviewed boards, 3 local-language titles, 4 page 2 of tier 1. Later tiers go only when a search is short |
| **Tracked link** | A pay-per-click redirect from Adzuna, Careerjet or Jooble. Stored for the person to open, never requested by WERA |
| **Token bucket** | The crawler's per-host pace: `rps` tokens a second up to `burst`, shared through Redis, plus a cap per vendor |
| **Upskills** | The page that counts what the jobs ask for that the CV doesn't show, and what to add first |
| **Via** | Which API or site a job was found through ("Search 13 Nov · via Reed") |
| **Watch** | One account's watch on one shared board (`account_watches`); `pinned` keeps it whatever discovery does |
| **Watchlist** | The channel that reads every watched ATS board each morning (or, in `corpus` mode, the account's matches from the corpus), and closes jobs that left a feed that answered |
| **Watermark** | How far into the corpus an account has been matched: `(changed_at, id)` in `match_queue`, moved only after a pass's jobs are saved |
| **Worker** | `wera worker` (M34): threads that claim accounts from `match_queue` and run their corpus pass. Not the API's uvicorn workers |
| **Weekly budget** | The account's model spend over the last 7 days, refused at 100% (`weekly_budget_usd`, $1.50; COST-01) |

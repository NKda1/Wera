# Sources

Where WERA's jobs come from, how each source is called, and the rules that gate it. Every paid or rate-limited provider is called through the provider guard ([Caching and limits](Caching-and-limits.md)).

## The rules first

| Rule | Where it is enforced |
|---|---|
| **The terms gate.** A board, job API or international organisation is used only once a person has read its terms (and robots.txt) and recorded the date in `terms_reviewed_on`. `null` means listed and never called. No code path sets the date | `config/sites.yaml`, `feeds.<id>.terms_reviewed_on` in `config/wera.yaml`, `config/organisations.yaml` |
| **robots.txt, read as RFC 9309 says**: the longest matching rule wins, `Allow` wins a tie, `*` and `$` are honoured, a group naming `WERA` is obeyed over `*`. A host whose robots.txt can't be read counts as refusing. Verdicts are cached in Redis for 7 days (`wera:robots:<host>`) | `wera_agent/sources/robots.py` |
| **A refusal is final.** A 401/403/429/503 or a bot check is never retried or worked around. No CAPTCHA solving, stealth browsing or proxy rotation | `sources/hunt.py`, `sources/harvest.py` |
| **LinkedIn is never fetched.** Its jobs arrive only through alert emails; every open search carries `-site:linkedin.com`; the HTTP client refuses linkedin.com | `wera_agent/http.py` (`is_denied`) |
| **Only the public internet** (SEC-07, M41). Every request, every redirect hop and every request a rendered page makes must go to a public address on port 80 or 443: private, loopback, link-local, CGNAT, multicast, IPv6 unique-local and the cloud metadata addresses (169.254.169.254, fd00:ec2::254) are refused with `ADDRESS_NOT_ALLOWED`, whatever name points at them. The shared client connects only to the address it checked, so a name can't swap to a private one between the check and the connect (DNS rebinding). Redirects are followed by hand, five at most, each hop checked; page bodies are streamed and reading stops at the cap (3 MB a page, 500 KiB for robots.txt). In the browser rung, WERA reads each document itself and hands it to Chromium; a script's own requests are checked by URL but connected by Chromium | `wera_agent/netguard.py`, `http.check` and `http.fetch`, `sources/browser.py` (`_route`) |
| **Tracked links are never requested** (Adzuna, Careerjet, Jooble): a request would register as a paid click. The employer's original is looked up instead | `normalise.is_tracked_link`, `harvest._gate` |
| **Polite pacing.** The watchlist reads a board at most daily and the liveness re-check one request per posting per day at most. The crawler reads a board every 2–48 hours, but through a token bucket per host and a cap per vendor, waiting for a turn rather than sending anyway, and halving a host's rate on a 429 or 5xx | `graphs/recheck.py` (`MIN_HOURS_BETWEEN` 20), `crawler/ratelimit.py` |
| **No CV text is sent to a job API**: only the plan's titles and places | `sources/feeds/__init__.py` |

## Job APIs

Asked as tier 0 of a board search ([How a search works](How-a-search-works.md#stage-2a-tier-0-the-job-apis)). Each is skipped, and the step log says why, while its key is unset, its terms aren't reviewed, it is `enabled: false`, or no ticked country is one it covers. Registry: `sources/feeds/__init__.py:FEEDS`; one adapter per API in `sources/feeds/`.

### Full text (the posting is read from the API)

| API | Endpoint | Auth (`.env.local`) | Where | Notes | Terms reviewed |
|---|---|---|---|---|---|
| **Reed** | `GET reed.co.uk/api/1.0/search`, then `/jobs/{id}` for the full text | `REED_API_KEY` | GB | `graduate=true` near the city (15 miles); results over 21 days dropped before queueing; `max_searches` 8 | 2026-11-13 |
| **USAJOBS** | `GET data.usajobs.gov/api/Search` | `USAJOBS_API_KEY` as `Authorization-Key`, `USAJOBS_EMAIL` as `User-Agent` | US federal | `Fields=Full`, `DatePosted=21`, graduate hiring paths at early-career levels; `max_searches` 3 | 2026-11-13 |
| **ReliefWeb** | `POST api.reliefweb.int/v2/jobs?appname=…` | `RELIEFWEB_APPNAME` (an approved appname, not a key; others get 403) | Everywhere | UN agencies, international organisations, NGOs; last 21 days; `max_searches` 3 | **not reviewed** (off) |
| **Himalayas** | `GET himalayas.app/jobs/api/search` | `HIMALAYAS_API_KEY` as `Authorization: Bearer` | Remote, any ticked country | One search a role and country; skipped for a profile that says no to remote; `max_searches` 12; guard day 2,000 (its own limit is 10,000/day, 60/min). Rechecks use its status endpoint | 2026-11-22 |
| **Arbeitnow** | `GET arbeitnow.com/api/job-board-api?page=N` (and `arbeitnow.co.uk` when GB is ticked) | none | DE, NL, AT, CH, GB, or remote | No search: up to `max_pages` (10) of the latest jobs, each page cached a day, matched to the plan's titles and places locally, at most `max_leads` (40) leads | 2026-11-22 |

### Snippets (a lead; the original is looked up)

| API | Endpoint | Auth | Where | Notes | Terms reviewed |
|---|---|---|---|---|---|
| **Adzuna** | `GET api.adzuna.com/v1/api/jobs/{country}/search/1` | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | 19 countries | 50 results a search; `max_searches` 20; guard day 200. Its card shows Adzuna's linked label. **Commercial use needs Adzuna's licence: a blocker before accounts** | 2026-11-13 |
| **Careerjet** | `GET search.api.careerjet.net/v4/query` | `CAREERJET_API_KEY`, `CAREERJET_REFERER` | the locales WERA maps (about 20) | Its terms require the searching person's IP and browser on every call; the web proxy forwards them and the run holds them in Redis for an hour (`wera:person:<run>`). **Scheduled runs skip it.** The key works only from IPs registered on the publisher account; from any other address it answers 403, which now opens its breaker for an hour for every search (below). `max_searches` 12; guard day 300 | 2026-11-13 |
| **Jooble** | `POST jooble.org/api/<key>` | `JOOBLE_API_KEY` (in the path; never written into a Redis key, masked in logs) | about 30 countries | `max_searches` 12; guard day 300 | 2026-11-22 |

A snippet lead's original is found with one Serper query (`"<title>" "<company>"`, minus aggregators and refusing hosts): the first result that is a posting, not on an aggregator, names the company and carries most of the title's words. Leads not looked up, or with no original found, become previews; a preview whose original is never found can be scored on its summary, rough-only.

The guard's daily figures for Adzuna, Careerjet, Arbeitnow, Jooble, Reed and USAJOBS are cautious guesses (none states a daily limit). Set them from each account's real terms.

**A refusal is remembered.** A job API that answers **401 or 403** opens its breaker for an hour (`feeds.REFUSED_SECONDS`, 3,600 s; SPEC 3.58), for every search on the platform, so a key that isn't accepted (Careerjet from an unregistered address) costs one call an hour rather than one per search. `wera providers status` shows it; fix the cause, then `wera providers reset <provider>`.

### Bulk harvest and pre-warm (M35)

Built, **off by default** (`harvest.enabled: false`). `wera harvest` (03:30 UTC when on; `--feed`, `--dry-run` by hand) writes job APIs' postings into the shared corpus as feed postings (`source_kind = feed`):

| API | How it is harvested |
|---|---|
| Himalayas | Its browse list, newest first, until a page the corpus already holds (`harvest.feeds.himalayas.max_pages`) |
| Arbeitnow | Its latest pages, read through the answers searches share, so a search the same day pays nothing |
| Reed | Only for countries some account targets: the most-wanted roles across those accounts (`max_queries`), and details only for postings the corpus doesn't hold (`max_details`) |
| USAJOBS | Only when some account targets the US: postings from the last `days` (2) |
| Adzuna, Careerjet, Jooble | **Never harvested**: pay-per-click links, and Careerjet needs the person's IP. Cache only |

Feed postings close at their closing date or at `harvest.max_age_days` (21). The feed's own `enabled` and `terms_reviewed_on` gate a harvest as they gate a search.

`wera prewarm` (04:30 UTC when `harvest.enabled` and `harvest.prewarm.enabled`) asks each API's most-asked (title × place) questions across every account's profile once each, under the search's own answer keys, at most `max_per_provider` (50) a night, so the day's searches find them in the shared 24-hour answers. Both run in the scheduled reserve on a pooled guard (the `_platform` account) and are paced by the crawler's limiter (`harvest.hosts`, over `crawler.hosts`).

## Serper (Google)

`sources/serper.py`, `POST google.serper.dev/search`, `SERPER_API_KEY`. Used for tiers 1–4 of a board search, for lookups (a snippet lead's original, an aggregator copy's original, a preview read, the company brief's site search), and as needed by discovery tooling.

| Limit | Value |
|---|---|
| Per search | `max_serper_queries` 50 queries plus `lookups_per_search` 25 lookups |
| Per day (platform) | `guard.monthly.serper` 50,000 → about 1,666 a day. Searches stop at `stop_at` (0.8) of the day, interactive ones a further `scheduled_reserve` (0.2) short so scheduled runs keep their share; **lookups may use the whole day**, so the rest is the lookups' reserve. The searches' share is also split fairly between the accounts searching that day |
| Shared answers | 6 hours (`cache_minutes_by.serper`) |

When Serper's day is spent or its breaker is open, a search falls back to Firecrawl's search (6 at most).

## Firecrawl

`firecrawl-py`, `FIRECRAWL_API_KEY`. Credits at Firecrawl's published rates (`sources/firecrawl_search.py`).

| Use | Credits |
|---|---|
| A search (board discovery, site discovery, Serper's stand-in), 10 results | 2 |
| A links-only render of a JavaScript listing page (the hunter) | 1 |
| A JSON-format page scrape, the read ladder's last rung | 5 |

Three caps, all refusing rather than overspending: `max_credits_per_run` (150) and `max_pages` (10 paid reads) per run; `max_credits_per_week` (600) per account over any 7 days; and, since M31, a **platform day** (`guard.monthly.firecrawl` 5,000 → about 166 a day) checked before every scrape, render, search and discovery query (`firecrawl_search.platform_allows`). linkedin.com is excluded from every call.

## ATS vendors

Public job-board APIs, no key (`sources/ats_feeds.py`). Read daily by the watchlist ([The watchlist](The-watchlist.md)) and by the recheck sweep. The board token is the employer's id in its careers URL (`sources/ats_tenants.py`).

| Vendor | List endpoint | Details | Format | Found by discovery |
|---|---|---|---|---|
| Greenhouse | `boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true` | in the list; `…/jobs/{id}?questions=true` for the form | JSON | yes (group 1) |
| Lever | `api.lever.co/v0/postings/{token}?mode=json` | in the list (description, lists and `additional` joined) | JSON | yes (group 1) |
| Ashby | `api.ashbyhq.com/posting-api/job-board/{token}` | in the list | JSON | yes (group 1) |
| Recruitee | `{token}.recruitee.com/api/offers/` | in the list | JSON | yes (group 2) |
| Personio | `{token}.jobs.personio.de/xml` | in the list | XML | yes (group 2) |
| Workable | `apply.workable.com/api/v1/widget/accounts/{token}?details=true` | in the list | JSON | yes (group 2) |
| SmartRecruiters | `api.smartrecruiters.com/v1/companies/{token}/postings`, 100 a page to `totalFound` (M33) | `…/postings/{id}`: up to 25 a board on the watchlist; the crawler only for postings it doesn't hold, up to 500 a read | JSON | yes (group 2) |
| Teamtailor | `{token}.teamtailor.com/jobs.rss` | in the feed | RSS | yes (group 2) |
| BambooHR | `{token}.bamboohr.com/careers/list` | `…/careers/{id}/detail`, as SmartRecruiters | JSON | yes (group 2) |
| Pinpoint (M33) | `{token}.pinpointhq.com/postings.json` | in the list | JSON | yes (group 2) |
| Gem (M33) | `api.gem.com/job_board/v0/{token}/job_posts/` | in the list | JSON | yes (group 2) |
| Polymer (M33) | `api.polymer.co/v1/hire/organizations/{token}/jobs` | `…/jobs/{id}`, as SmartRecruiters | JSON | yes (group 2) |

Every vendor above is read unless its `ats_vendors` entry in `config/wera.yaml` says `enabled: false` (`ats_feeds.vendor_allowed`); Pinpoint, Gem and Polymer are listed there so they can be switched off. A switched-off vendor's boards are recorded in `companies` and never fetched, watched or adopted.

**Removed (14 Dec):** Workday, Rippling, Breezy and Manatal employer boards. Their terms don't allow commercial use. Boards stored for them before then stay in `companies`, inert. The international organisations' own Workday sites (below) are a separate reader and stay.

Each watchlist fetch goes through the shared board cache (20 h), a one-request-a-second pace per host, and a breaker per vendor; the crawler uses its own rate limiter instead ([Caching and limits](Caching-and-limits.md#the-crawlers-rate-limiter)). `ats_feeds.FETCHERS` is the hook for vendors that need more than one request (SmartRecruiters and Polymer pages and details). A list cut short by a page cap is marked truncated, and nothing is closed for it. `board_from_url` reads every vendor's links, skipping a locale segment.

## International organisations

`config/organisations.yaml`, read on the watchlist run (SRCH-34, `sources/organisations.py`), each through the calls its own careers page makes. **All six ship with `terms_reviewed_on: null`, so none is fetched until a person reviews it.**

| Organisation | Platform | How |
|---|---|---|
| United Nations Secretariat | `un_careers` | RSS `/jobfeed`, each posting from `/api/public/opening/joV2/<id>/en` |
| WHO, WIPO | `taleo` | the job-board list (`careersection/rest/jobboard/searchjobs`) and posting pages |
| WTO, IMF | `workday` | `/wday/cxs/<tenant>/<site>/jobs` |
| ITU | `successfactors` | server-rendered `/search/` and `/job/` pages (robots.txt disallows `/services/`) |

Two steps: a list entry is judged by the filters on its own fields, and only one that passes is read in full, at most `max_details` (40) a run, newest first. Every listed id is reported, so a post that wasn't read isn't closed. Grades (P-2, NO-B, G-5, YPP, JPO…) decide a post's level and who may apply (`domain/grades.py`). The World Bank Group has no readable feed and isn't listed.

## Reviewed job boards

`config/sites.yaml`: the boards a board search may ask with `site:` queries, each with `countries`, `region`, an optional `posting_pattern` and `terms_reviewed_on`. Reviewed today: Bright Network, Gradcracker, Welcome to the Jungle, Built In London, Totaljobs. Otta, Milkround, CWJobs, IT Jobs Watch, The Student Room, Visionaries, eFinancialCareers and jobs.ch are listed unreviewed.

**WERA proposes boards; a person approves them** (SRCH-12). Every `discover_every_days` (7), a board search runs about two unrestricted Firecrawl searches from the target titles and appends hosts that look like boards (several posting paths, several titles), after a free robots.txt check, with `terms_reviewed_on: null`. Discovery is append-only, capped by `max_sites`, and never proposes a declined board again. Reviewing is `POST /sites/{domain}/review` from Settings.

## Other channels

- **Alert inbox** (`sources/inbox.py`): a dedicated mailbox over IMAP, read-only (`BODY.PEEK`), every 3 hours. Only senders in `config/senders.yaml` whose DKIM signature verifies and aligns are read; anything else is recorded as rejected. Cards are parsed per sender, with `email.extract` (fast tier) as the fallback, and resolved to the employer's posting without touching LinkedIn. The email body isn't stored.
- **Manual import** (`POST /jobs/import`): a URL or pasted text. ATS URLs resolve to the vendor's JSON; other URLs are read once; a LinkedIn URL is never fetched — the person is asked to paste the description.

## Still open

- **Corpus-first search** (M35, second part, behind `search.corpus_first`) isn't built: until it is, harvested feed postings sit in the corpus and searches benefit only through the shared answers.
- Before accounts: commercial quotes from Adzuna, Careerjet and Reed are open risks in the plan.

# WERA

An open-source, agentic job-application assistant that you run yourself.

WERA reads your master CV, works out what to search for, finds roles across job boards, your
alert inbox and employers' own ATS boards, scores them against your CV with evidence you can
check, and turns the ones you approve into a tailored CV, a cover letter and an answer pack.

**A human approves every shortlist and every document.** There is no code path that submits an
application or sends a message, and every line WERA writes about you cites a bullet id from
your own CV — if it can't, the citation guard drops it.

---

## Quickstart

You need [Node 24+](https://nodejs.org) with pnpm (via `corepack`),
[uv](https://docs.astral.sh/uv/), a local [Postgres 17](https://www.postgresql.org/) and, for real
searches, [Redis](https://redis.io/).

```bash
git clone <your fork> wera && cd wera
createdb wera_demo              # demo mode's own database (the agent doesn't create it)
corepack pnpm install
corepack pnpm dev
```

Open <http://localhost:3000>.

That's it — **no keys, no accounts.** A fresh clone starts in demo mode with a fictional CV, a
shortlist, and drafted packs to look at. Demo mode makes **zero outbound requests**: the model
calls are answered by deterministic responders, the network is blocked, and the data lives in its
own database (`DEMO_DATABASE_URL`, default `postgresql://localhost/wera_demo`) so it can never mix
with anything real. Demo mode is for looking at the UI; check real behaviour with real keys.

`pnpm dev` starts both processes — the Python agent on `127.0.0.1:8787` and Next.js on `:3000` —
and generates a fresh `AGENT_TOKEN` that only those two share.

### Then, for real use

```bash
cp .env.example .env.local      # .env.local is git-ignored, and gitleaks blocks a key in a commit
```

Fill in what you have and set `WERA_DEMO_MODE=false`. Channels fail independently: with no
inbox configured the alert channel says so and the others still run, and a board search with a
missing or rejected key records its error on that channel's run row rather than failing the
run. The agent is the only process that reads a key; the web app never holds one.

| Variable | For |
|---|---|
| `LLM_API_KEY` | OpenRouter. **Set a per-key credit limit on it** — belt and braces with WERA's own weekly budget. |
| `FIRECRAWL_API_KEY` | Board search. Only the searches themselves now; pages are read locally (see below). |
| `ALERTS_IMAP_*` | A **dedicated** mailbox for job alerts, with an app password. WERA opens it read-only and never marks anything read. |
| `DATABASE_URL` | Postgres for your real data (default `postgresql://localhost/wera`; the hosted beta uses Supabase's session pooler). WERA runs on Postgres only; SQLite is used by the unit tests alone. |
| `REDIS_URL` | Redis for the search queue, shared provider answers and daily meters (default `redis://127.0.0.1:6379/0`; Upstash when hosted). A search refuses to start without it. |
| `LOGFIRE_TOKEN` | Optional tracing. Without a token nothing is sent, whatever else is set. |

Your real data starts empty. WERA seeds a CV and a search profile to edit, but never seeds
jobs outside demo mode — a fictional vacancy on a real shortlist is indistinguishable from a
real one.

### Setting it up for you, in order

```bash
# 1. Master CV → Import → upload your CV as a PDF or DOCX. Check every section,
#    especially the dates, then save it.
# 2. Jobs → "Regenerate from CV". You see what would change and pick what to keep.
#    This is the step that decides what WERA looks for; the CV alone changes nothing.
# 3. Find employers worth watching, from the titles that profile now holds:
cd services/agent && uv run wera discover
```

Step 3 searches the ATS vendors' board domains (Greenhouse, Lever, Ashby, then Recruitee, Personio,
Workable, SmartRecruiters, Teamtailor, BambooHR, Pinpoint, Gem and Polymer) for your titles — two
Firecrawl searches a title, 2 credits each — confirms each board against its live feed, and writes
the survivors to the shared `companies` table in the database, where your account adopts the ones
that fit your titles. `config/companies.yaml` holds only the watchlist's settings and any boards you
pin by hand. After that discovery refreshes itself weekly, and the boards are read **free** every
morning. A board you added by hand is never removed or retired by discovery.

Then press **Search now** on the Jobs screen for the first real run.

### Optional: a headless browser

```bash
cd services/agent
uv sync --extra browser && uv run playwright install chromium
```

WERA reads job pages itself rather than paying Firecrawl to — JSON-LD first, then the employer's
own ATS feed, then the fast model tier. That all works over plain HTTP, so **this step is
optional**. What it adds is the boards that render their listings in JavaScript, which plain HTTP
sees as an empty shell. Chromium is a ~150 MB download, which is why it isn't part of
`pnpm install`; without it those pages fall through to a 5-credit Firecrawl scrape, and the run
panel tells you how many did (`18 free, 2 paid`).

It is also what `careers.google.com` needs. That board ships in `config/sites.yaml` with
`terms_reviewed_on: null`, so WERA loads it, shows it, and **fetches nothing** until you have
read Google's terms and recorded the date yourself.

---

## What it costs

Model spend is a few dollars a month for one active person — one intake run a day, 25 jobs scored
a day and ten applications a week — and the default model budget is **$1.50 a week** per account
(`weekly_budget_usd`; hosted, an account can't raise it above that unless it is an admin). The
figures below were measured before the cheaper scoring of December (SPEC 3.52, 3.58), so they are
an upper bound:

| | Monthly |
|---|---:|
| Fit scoring + keyword extraction | $2.48–3.20 |
| Application packs (~43) | $0.14–0.30 |

Per application, models cost about **$0.06–0.08**, mostly the eleven jobs scored for each one
applied to rather than the writing.

**Firecrawl used to be ~85% of the bill**, at $19/month for the Hobby plan. Almost all of that
was page scraping: a search costs 2 credits and a JSON-format page scrape costs 5, so ~22 pages a
run were about three quarters of every credit spent. WERA now reads those pages itself
(`services/agent/wera_agent/sources/extract.py`) and only pays Firecrawl for a page no free rung
could read — so what remains is the searches, roughly a fifth of what it was.

How much that actually saves you depends on the boards in your profile, which is why it is
measured rather than promised: every run records how many pages it read free and how many it paid
for, and the Jobs screen shows both (`18 free, 2 paid`). Watch that number for a run or two before
changing your Firecrawl plan.

Three caps keep spend bounded, and all of them refuse rather than overspend: a **weekly USD
budget** on model calls (refused at 100%, warned at 80%), a **per-task deadline** so one call
can't hang a draft, and a **per-run Firecrawl credit cap** counted in Firecrawl's own units —
which now bounds *paid* page reads only, since free ones cost nothing to allow. Above them sit
platform-wide daily meters per provider (Serper and Firecrawl from their monthly plans). See the
wiki's [Caching and limits](docs/wiki/Caching-and-limits.md) for the full list, and
[Config reference](docs/wiki/Config-reference.md) for every key in `config/wera.yaml`.

---

## Commands

```bash
corepack pnpm dev                 # agent + web together (what you want)
corepack pnpm test                # web unit tests, then the agent suite
corepack pnpm build               # production build of the web app

cd services/agent
uv run wera serve                 # the agent on its own (needs AGENT_TOKEN set)
uv run wera migrate               # apply database migrations
uv run wera reset                 # delete this mode's database and seed it again
uv run wera schemas               # re-export the Pydantic contracts to packages/schemas/json
uv run wera supabase              # re-export the Postgres schema to supabase/schema.sql
uv run wera discover              # find ATS boards hiring for your titles (--dry-run to preview)
uv run wera docs generate         # regenerate the wiki's CLI and config reference pages
uv run playwright install chromium  # optional: read JavaScript-rendered boards (needs --extra browser)
uv run wera eval                  # the golden eval (see below)
uv run pytest -q                  # the agent suite, network blocked
uv run ruff check . && uv run ruff format .
```

### The golden eval

Twenty job ads in `fixtures/golden/` are hand-scored once, and every candidate model is measured
against them. **Run this before changing a model id** — a scoring tier that drifts two points
high re-orders every morning's shortlist and nothing in the product would tell you.

```bash
uv run wera eval                                   # demo responders: proves the harness runs, costs nothing
uv run wera eval --model qwen/qwen3.8-max-0902     # live, against a real key
uv run wera eval --strict                          # exit non-zero below 80% agreement
```

It reports agreement within ±1.5 of your hand scores, keyword recall, and what the run cost,
and writes a markdown and JSON report to `data/eval/`. Every run uses a throwaway database, so
it never touches your real shortlist — which also means a live eval's spend is not added to the
weekly budget, so the report prints the cost for you to read.

Hand scores start empty. Fill in `fixtures/golden/hand_scores.yaml` (one number per ad, 0–10,
scored against the CV in `fixtures/demo/cv.json`) and the agreement figure appears. Re-score if
you change that CV: a hand score is a judgement about one CV against one ad.

---

## How it's built

```
Browser → Next.js route handlers (BFF) → FastAPI + LangGraph → LangChain → OpenRouter → Pydantic
```

- **Python owns the data and the logic.** The Next.js route handlers forward to the agent over
  loopback and hold no provider keys. Document rendering (PDF, DOCX) is the one piece of logic
  still in TypeScript, because that's where the libraries are.
- **Pydantic is the canonical schema.** JSON Schema is exported from it and the TypeScript types
  are generated from that. CI fails if either is stale.
- **One way out to a model.** `llm/gateway.py:structured()` is the only function that reaches a
  provider, so the budget check, the contact redaction, the untrusted-data wrapping, the
  validation and the cost accounting can't be skipped.
- **The gates are LangGraph `interrupt()` calls** against a checkpointer, so a decision waiting
  on you is still waiting after a restart.
- **The cheap checks run first:** hard filters, then local embeddings, then a model. Against 15
  real ATS boards carrying 3,913 live vacancies, the free filters left 88 — the single biggest
  reason being "not one of your target titles". Nothing reached a model until then.
- **The cheap *readers* run first too.** A job page is tried as JSON-LD, then as the employer's
  own ATS feed, then rendered in a browser, then given to the fast model tier — and only a page
  none of that could read is paid for (`sources/extract.py`). Each rung exists for the pages the
  one above it couldn't answer.
- **A tailored CV is selected, not written.** `cv.tailor` returns bullet *ids*; the wording is
  copied from your master CV in code. So the same job produces the same CV twice, and a line that
  drifted from what you wrote is not something the contract can express.
- **The watchlist maintains itself.** Discovery is paid and weekly; watching is free and daily.

**The repo wiki, [`docs/wiki/`](docs/wiki/Home.md), is the place to start**: how a search works,
the watchlist and shared corpus, scoring, sources, caching and limits, the database, runbooks, a
glossary and a decision log, plus a generated [CLI reference](docs/wiki/CLI-reference.md) and
[config reference](docs/wiki/Config-reference.md). `WERA system/SPEC.md` is what WERA must do, with
the requirement ids the code comments refer to; `WERA system/ARCHITECTURE.md` is the original
design, and where it disagrees with the wiki, the wiki follows the code.

---

## Where your data goes

- **CVs and job-search activity are personal data**, and WERA treats them that way.
- Contact details live apart from the CV and are **redacted before any prompt is built**; they
  reappear only in the rendered PDF and DOCX.
- Model calls are routed with `data_collection: "deny"`, so no provider that trains on prompts
  is used.
- `llm_calls` records **metadata only** — task, model, token counts, cost, latency. No prompt
  text, no completion text, no provider error bodies.
- **WERA never touches linkedin.com.** LinkedIn jobs arrive only through alert emails you
  already receive; their URLs are stored and never fetched (User Agreement §8.2).
- A site is searched only after its terms have been reviewed and recorded in `config/sites.yaml`.

See [SECURITY.md](SECURITY.md) to report a leak or a vulnerability.

---

## Licence

AGPL-3.0-only — see [LICENSE](LICENSE). If you run a modified WERA as a network service, the AGPL requires you to offer its users the source of your modified version (section 13).

The place names WERA reads a job's country from (`services/agent/wera_agent/domain/places_data/`) are
from [GeoNames](https://www.geonames.org/), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
`services/agent/scripts/build_places.py` rebuilds them.

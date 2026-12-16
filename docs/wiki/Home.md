# WERA wiki

WERA is an open-source, agentic job-application assistant (AGPL-3.0). It reads a person's master CV, works out what to search for, finds roles across job APIs, Google (through Serper), employers' own ATS boards and a job-alert inbox, and scores each role against the CV with evidence the person can check. For the roles the person approves, it drafts a tailored CV, a cover letter, an ATS report and an answer pack. **A human approves every shortlist and every document.** No code path submits an application or sends a message, and every line WERA writes about the person cites a line of their own CV.

## Who it is for

| Reader | What they need from this wiki |
|---|---|
| A developer on the project | How the pieces fit, where the code is, how to run and test it |
| Whoever operates the hosted beta | Limits, caches, telemetry, and what to do when something breaks |
| A self-hoster | Getting started, the keys, demo mode versus live |
| A reviewer | Why things are the way they are (the decision log), and the rules that must not break |

The product spec is `WERA system/SPEC.md` (requirement ids such as `SRCH-20` or `MATCH-04`, which the code comments cite). `WERA system/ARCHITECTURE.md` is the original design document; parts of it predate Supabase and the job APIs, so where it and this wiki disagree, this wiki follows the code.

## Map

| Page | What it covers |
|---|---|
| [Getting started](Getting-started.md) | Prerequisites, `pnpm dev`, `.env.local`, demo versus live, databases, Redis, tests, lint |
| [Architecture](Architecture.md) | Processes, how they talk, accounts and row-level security, a diagram |
| [How a search works](How-a-search-works.md) | The board search pipeline: plan, job APIs, Google tiers, reading, filters, scoring, progress |
| [The watchlist](The-watchlist.md) | Employers' ATS boards: discovery, adoption, the morning pass, closing, the 07:20 sweep, retirement, the shared corpus and the matcher |
| [Scoring](Scoring.md) | `fit.score` and `fit.rough`, totals in code, weights, the score cache, limits, provider routing |
| [Packs and letters](Packs-and-letters.md) | Drafting a pack, the citation guard, letters, the ATS optimiser, the master letter, Upgrade CV, Improve with Luna |
| [Sources](Sources.md) | Every job API, ATS vendor, Serper, Firecrawl, international organisations, and the terms gate |
| [Caching and limits](Caching-and-limits.md) | The provider guard (shared answers, locks, breakers, meters), crawl cache, board cache, embeddings |
| [Database and migrations](Database-and-migrations.md) | Supabase versus SQLite in tests, Alembic, writing a migration, RLS, account scoping, backups |
| [Telemetry](Telemetry.md) | Logfire, OpenRouter broadcast, the local archive, useful queries, dashboards |
| [Privacy and data](Privacy-and-data.md) | What is stored where, account erase and export, the Redis keys per account, cookies and consent, the legal review checklist |
| [Security and admin](Security-and-admin.md) | Request limits, cross-site requests, security headers and the CSP, the Turnstile bot check, admin roles, two-step sign-in, the admin audit |
| [Evals](Evals.md) | The golden eval, letter evals, search latency, the scale simulation |
| [Deploying](Deploying.md) | Environments (local, staging, production), the release image, `scripts/deploy.sh`, migrations, rollback, backups to S3 and the restore drill, secrets, email DNS |
| [Runbooks](Runbooks.md) | Known failures and their fixes |
| [Glossary](Glossary.md) | WERA's own words: pack, near miss, preview, fit bar, tier, board, watch, corpus… |
| [Decision log](Decision-log.md) | The major decisions from the SPEC changelog, newest first |

### Generated reference pages

These two are written by `uv run wera docs generate` (`wera_agent/docs_gen.py`), not by hand, and CI fails when they are stale (`wera docs generate --check`):

| Page | Source |
|---|---|
| [CLI reference](CLI-reference.md) | Every `wera …` command and flag, from the argparse parser in `wera_agent/cli.py` |
| [Config reference](Config-reference.md) | Every key in `config/wera.yaml`, from `WeraConfig` in `wera_agent/config.py`: type, default, the shipped value and the comments beside each field |

Don't edit them by hand. Change the parser, the config model or `config/wera.yaml`, then regenerate.

## Conventions on these pages

- **Paths.** Agent code is written from `services/agent/`, so `wera_agent/cli.py` means `services/agent/wera_agent/cli.py`. Web paths start `apps/web/`, config paths `config/`.
- **Commands** run from `services/agent/` unless they say otherwise. `uv run wera …` and `.venv/bin/wera …` are the same command.
- **Times** are local time unless marked UTC. Provider meters count UTC days.
- **People** are named by role: the owner, an admin, the person (whoever is using WERA).

## Rules that never change

These are enforced in code and tested. Treat a change to any of them as a product decision, not a refactor.

1. **No auto-submit, no auto-send.** Gate 1 (approve a job) and Gate 2 (approve a pack) are LangGraph `interrupt()` calls that survive a restart.
2. **Truthful tailoring.** A tailored CV's bullets are copies of master-CV lines (`Store._assert_verbatim`), and every written claim cites a bullet id; the citation guard drops what it can't vouch for.
3. **LinkedIn is never fetched.** LinkedIn jobs arrive only through alert emails; their links are stored and never requested.
4. **Tracked links are never requested.** Adzuna, Careerjet and Jooble give pay-per-click links; WERA looks for the employer's original instead.
5. **The terms gate.** A board, job API or organisation is used only after a person records `terms_reviewed_on`. No code sets that date.
6. **One way out to a model.** `wera_agent/llm/gateway.py:structured()` is the only call site. It checks the weekly budget, redacts contact details, validates the reply and records the cost.
7. **The agent holds the keys.** The web app never sees a provider key; the browser only calls WERA's own routes.
8. **Totals are computed in code.** A model returns sub-scores with evidence; it never returns the total.

## The 10k-user plan

The plan "Fetch once, filter once, match many" (milestones M31–M39) is mostly built and described on these pages: quick wins (M31), the shared postings corpus and crawler (M32), more ATS vendors (M33), latency fixes (SPEC 3.58), the matcher and worker pool (M34), bulk harvests and the nightly pre-warm (M35, first part), discovery at scale (M36) and this wiki (M39). **Every new process and scheduled pass is off by default** (`crawler.enabled`, `matcher.mode: legacy`, `harvest.enabled`, `discovery.<pass>.enabled`), so a fresh install behaves as before until each is switched on. Still to come, and marked "coming" where it matters: corpus-first search (`search.corpus_first`), the M37 clean-up (in progress), and the M38 re-measure.

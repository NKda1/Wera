# Evals

WERA measures before it changes a model, a prompt or a limit. Each eval runs on its own scratch database so the person's data is never touched, and live evals report what they cost. Demo-mode runs prove the harness works; **only live runs measure a model** (the demo responders are written to pass).

| Eval | Command (from `services/agent/`) | Measures | Run before |
|---|---|---|---|
| Golden | `uv run wera eval` | Scoring agreement with hand scores, keyword recall, cost, seconds | Changing a scoring model, prompt, rubric or host routing |
| Packs | `uv run wera eval --packs` | Whether drafted packs come back whole and guarded | Changing the writing tier |
| Letters | `uv run python -m wera_agent.evaluate letters …` | Letter modes side by side | Changing `letters.mode` or letter prompts |
| Letters-master | `uv run python -m wera_agent.evaluate letters-master …` | Time and cost of a letter from the master letter vs from the CV | Changing letter adaptation |
| Optimiser | `uv run python -m wera_agent.evaluate optimise …` | The CV-for-ATS optimiser's gain per model | Choosing the optimise tier's model |
| Search latency | `uv run python -m wera_agent.evaluate search-latency …` | One board search step by step against a baseline | Changing the search pipeline, caches or concurrency |
| Scale simulation | `services/agent/.venv/bin/python scripts/simulate_scale.py --out …` (from the repo root) | Demand on every shared resource at 100–10,000 users | Changing a limit, cache window or plan |

## The golden eval

Code: `wera_agent/evaluate.py`. Twenty job ads in `fixtures/golden/jobs.json` are scored by hand once in `fixtures/golden/hand_scores.yaml` (0–10, against the demo CV in `fixtures/demo/cv.json`, plus the keywords each ad names). Ads with no description (`gold-16`, `gold-17`) are rough-only and capped at 6.5, so a hand score above that can never agree.

```bash
uv run wera eval                                    # demo responders: the harness runs, costs nothing
uv run wera eval --model qwen/qwen3.8-27b           # live, against a real key
uv run wera eval --only gold-03 --only gold-07      # a subset
uv run wera eval --cv path/to/cv.yaml               # against another CV
uv run wera eval --strict                           # exit non-zero below the bar (CI)
uv run wera eval --set fit.score.reasoning=low      # an A/B variant, this process only
uv run wera eval --set models.scoring=<model-id> --set fit.score.max_tokens=1600
```

`--set` takes `TASK.reasoning|max_tokens|tier=…` or `models.TIER=…`, repeatable. The file on disk is never changed: the variant that wins is what a person then writes into `config/wera.yaml`.

**Where it runs.** On Postgres, a sibling database `<db>_eval` (`wera_eval`) on the same server, created if missing and wiped before every run — a separate database, so no `search_path` slip can reach the real one. On SQLite (tests), a temporary file. The scoring path is the real one (`nodes.fit` through the gateway, same prompts, schema and cache key); filters and the pre-filter are skipped so every ad is scored. Because the eval database is wiped, a live eval's spend is not added to the weekly budget: the report prints it.

**What it reports** (`data/eval/eval-<model>.md` and `.json` by default, or `--out`):

| Figure | Meaning |
|---|---|
| Agreement | Share of hand-scored ads whose computed total is within ±1.5 of the hand score. SPEC §12.2 wants ≥ 80% |
| Mean absolute error, bias | How wrong, and in which direction (positive: the model scores higher than the person) |
| **Fit bar agreement** | How many ads land on the same side of `surface.min_fit` (4) as the hand score — shown or hidden, which is what a score decides (M29) |
| **Seconds per ad** | Median and slowest wall time, score and keywords together (M29) |
| Keyword recall | Share of the expected keywords `keywords.extract` found; a live run must reach 0.8 |
| Axis means | Each sub-score's mean for ads that agreed and ads that didn't: where the disagreement is |
| Cost, calls | From the `llm_calls` rows the run wrote |

`--strict` passes when every ad scored and, on a live run, recall ≥ 0.8 and agreement ≥ 80% (or no hand scores yet). In demo mode only "every ad scored" is held: CI runs it that way on every push and keeps the report as an artefact.

Latest live figures (SPEC 3.52, after M29): agreement 55%, mean absolute error about 1.5, bias about 0, fit bar 18 of 20, p50 0.5–0.6 s per ad, about $0.70 per 1,000 calls. Agreement is below SPEC §12.2's 80% bar; a live run reaching it is one of the Phase 2 sign-off items still owed (`WERA system/ARCHITECTURE.md` §8).

### Packs

`uv run wera eval --packs [--ads N]` (default 5) drafts real packs for the best-scoring golden ads and judges what is checkable: came back whole, selected something, citations hold. It is how the writing tier's failure rate and token ceilings were set.

## Letters

```bash
uv run python -m wera_agent.evaluate letters --source <read-only db url> --finance 10 --cs 10 --out <file.md>
```

Writes each selected job's letter in both `letters.mode`s from the live database (read only) and compares them. `--visa` limits it to software posts that mention sponsorship.

### letters-master

```bash
uv run python -m wera_agent.evaluate letters-master --source <read-only db url> --user <account id> --n 10 --out <file.md>
```

`wera_agent/letter_speed.py` (M28, SPEC 3.53). Reads one account's CV, master letter, profile and up to `n` jobs it is acting on (one per company) from `--source` without writing there, then writes each job's letter twice in the eval database (`DATABASE_URL`, an `*_eval` one): from the CV (`paragraphs`) and adapted from the master letter (`master`, its fallback to paragraphs counted). Reports, per mode, p50 / p95 / mean seconds per letter, model calls and cost (claim check and repairs included), how often adaptation fell back, guard results, words, and each letter's text. Before it, the telemetry had only paragraph letters: p50 3.6 s, mean 4.9 s, worst 24.6 s.

### optimise

```bash
uv run python -m wera_agent.evaluate optimise --source <read-only db url> --n 15 --models qwen/qwen3.7-flash,z-ai/glm-5.3-flash --out <file.md>
```

Runs the CV-for-ATS optimiser on approved packs with each model and reports the ATS score gain.

## Search latency

```bash
DATABASE_URL=postgresql://…/wera_eval REDIS_URL=redis://127.0.0.1:6379/5 WERA_DEMO_MODE=false \
  uv run python -m wera_agent.evaluate search-latency --baseline <baseline.json> --out <file.md> [--save-baseline]
```

`wera_agent/search_latency.py` (SPEC 3.30). Runs one real board search and reports per-step seconds (planning, job APIs, searching, reading, scoring passes, embedding, total), cache hit rates (embeddings by memory/Redis/embedded; each job API's answers as cached, coalesced or fetched; Arbeitnow's day of matches) and jobs added by status. Against the baseline, a step more than 50% slower and at least 1 s slower is flagged and the command exits 1. The first run, or `--save-baseline`, writes the baseline.

It refuses to run unless `DATABASE_URL` is a `wera_eval` database, Redis is not db 0, and demo mode is off. Targets set in November (finance CV, GB/CH/NL, warm caches): job APIs ≤ 40 s, scoring ≤ 50 s for about 20 jobs, the whole search ≤ 150 s.

## The scale simulation

```bash
# from the repo root, with the agent's environment so the limits come from config/wera.yaml
services/agent/.venv/bin/python scripts/simulate_scale.py --out data/eval/scale.json
```

`scripts/simulate_scale.py` (M30, SPEC 3.54). A Monte Carlo over 40 simulated weeks at 100, 1,000 and 10,000 users for light, typical and heavy use. Nothing here calls a provider, a database or Redis.

- **Limits** are read from `config/wera.yaml` itself (guard days, cache windows, caps) and from `provider_guard` constants (board cache TTL, host pace, the fair-share floor).
- **Per-search and per-pass costs** are calibrated from one live account (`CALIBRATION`): 23 Serper queries and about 6 lookups a search, each job API's calls per search, 9.9 Firecrawl credits a search, a watchlist pass of ~3,000 postings taking ~92 s fetching, ~68 s filtering and ~62 s collapsing, ~4,800 job rows an account, $0.00095 a score.
- **Sharing is modelled**: queries and boards are drawn from a Zipf distribution over a pool, so only the *distinct* ones reach a provider, inside each cache window. The pools and exponents are assumptions, stated in the output.
- The **busiest day** of the week (p95 over the runs) is compared with each limit, because a daily cap breaks on the busy day.

It prints each resource's demand at 100, 1,000 and 10,000 users and where it breaks under typical use, and writes the full JSON. The findings that started the 10k-user plan are on [Caching and limits](Caching-and-limits.md#where-todays-limits-break). They are shown in the "WERA Scale Simulation" dashboard, which M38 extends (crawler requests per host, embedding CPU, corpus size, matcher seconds, DB connections, corpus-first API demand, Serper at the purchased plan) and republishes with before-and-after figures.

## Habits

- Run live evals off the real database and Redis db 0; send reports somewhere other than the repo if they aren't meant to be committed.
- Report the spend of any live run alongside its result.
- After a change to scoring or letters, re-run the golden eval and the letters-master eval live; after a change to the pipeline, `search-latency` against the saved baseline.

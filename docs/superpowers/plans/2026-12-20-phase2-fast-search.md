# Phase 2: fast, rush-proof search — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A search returns in under 4 minutes for one user and stays under ~2.5 minutes in a 1,000-user morning rush, by removing work (quadratic loops, wasted model calls, per-user board reads) rather than adding agentic steps.

**Architecture:** Five milestones, each stopping for the user's review (the user commits). M1 caps the keyword list in the schema. M2 switches on the corpus that already exists (M32–M37) and starts keeping each decision's ad. M3 removes the quadratic and repeated work in merge/save/judge. M4 adds per-account golden evals with a change gate. M5 measures live against runs 413/416/417.

**Tech Stack:** Python 3.12 agent (`services/agent`, SQLAlchemy, Alembic, Pydantic, rapidfuzz 3.14, LangChain→OpenRouter), Postgres on Supabase, Redis (Upstash), pytest.

**Spec:** the user's 16 Dec scope (corpus on + per-account golden evals) plus this session's findings: `~/.claude/jobs/da72b521/tmp/sim/rush_sim.py` and `results.json` (rush simulation), `~/.claude/jobs/da72b521/tmp/probe_kw.py` (keyword probe), memory `wera-dec3-plan.md` (16 Dec entries).


> 20 Dec: Phase 2 of `docs/superpowers/plans/2026-12-19-launch-roadmap.md`. Tasks 1–7 are the 16 Dec "Scale-Ready Search" plan (`~/.claude/plans/make-the-plan-using-modular-babbage.md`) Milestones 1–3, unchanged; its Milestones 4–5 (per-account evals, live measurement) are Phase 4. Tasks 8–9 are added: the folded-in database items from the roadmap, and the open minor findings from Phases 1 and 3.

## Context

Measured on the live account (10–14 Dec): a search takes 4–12 minutes. Causes found (systematic-debugging, root causes confirmed by evidence):
- `keywords.extract` fails 23.8%: `KeywordList.keywords` has **no maxItems**, so gemini-2.5-flash-lite lists 41–95 terms and runs past 3,000 tokens. With a schema cap of 25 Gemini went 12/12 at 1.5–3.3 s (probe). Gemini rejects a cap of 33.
- Watchlist cold pass 8.5 min: `ats_feeds.fetch_all` reads boards one at a time; SmartRecruiters at 1 req/s with 25 details per board. The corpus removes this path entirely.
- Save 48–126 s, rising with *new* jobs: `Store._copy_of` scans every saved job of the employer per new job (O(new × b)) and recomputes the new job's bare title per iteration; every hidden job (~11k per pass) is saved.
- Merge 8–18 s: `dedupe.collapse` compares each job with its whole employer+city bucket (O(b²)), recomputing keys/titles per pair.
- Judging re-runs setup each of 5–7 rounds; the waiting-list read takes 8–26 s though only 203 rows are `new` (cause unconfirmed — measured before fixing, Task 7).
- Rush simulation (2 agent processes, 128 model calls in flight): 1,000 users → today 132 min, fixes only 11.8 min, corpus only 52 min, **fixes + corpus 1.8 min**. `provider_guard.pace` gives up after 5 s, so 68% of board requests break pace at 1,000 users today (429 risk); 0% with the corpus.

User decisions (16 Dec): golden ads guard the eval until an account has ≥5 coded rejects with ads; backfill the 78 decisions whose ad still exists; one-off prune of hidden non-near-miss jobs (dry run first); `harvest.enabled: true` is intended — fix SPEC 3.61. Dropped from scope: ranked "every matching job" list, Gradcracker routes, looser title filter, board retagging, sharing posting work across accounts.

## Global Constraints

- Efficiency first: no new LLM task or pipeline stage in this plan; every change removes calls, rows or comparisons.
- Behaviour-preserving refactors (Tasks 3–5) must give identical results to the old code on the same input (equivalence tests).
- The user commits; each milestone ends at a review stop. Never commit, never push.
- After Python changes tell the user to restart `pnpm dev` (agent runs without reload).
- Live database is read-only for evals; scoring goes to `wera_eval` (existing scratch DB, `evaluate.py` ~line 450).
- Eval reports: account ids, role families, counts, scores only — never CV or job text; admin-only.
- Eval budget: `--max-usd` default 1.00; never touches an account's weekly budget.
- Minimum usable decisions per account: 15. AUC only with ≥5 coded negatives (`not_my_field`, `wrong_level`) with ads.
- Gate: overall fit-bar agreement must not fall; no role family drops > 5 points; golden-ad agreement must not fall.
- Shadow pass bar: `wera match compare` recall ≥ 98%; corpus-first finds ≥ what the live search finds on the same profile.
- Docs: SPEC changelog row per milestone (next 3.75…), wiki pages touched where behaviour changes.

## Review Focus

1. A fallback model (no schema enforcement, e.g. qwen3.7-flash) returns > cap keywords → truncated in code, never refused (Task 1).
2. Two sightings of one posting in different batches/rounds of the same pass still merge after the NearIndex refactor (Tasks 4–5: equivalence + cross-round test).
3. A hidden job that later becomes kept (profile change) is saved then, and a near miss stays saved for Upskills (Task 6).
4. Prune never deletes a job with a decision, application, fit report or near-miss reason (Task 6).
5. Eval with an account below 15 usable decisions, or with zero negatives, reports "not enough data" instead of a misleading 100% (Task 9).

---

## Milestone 1 — Keyword list capped in the schema

### Task 1: Cap `KeywordList.keywords` at the largest size Gemini accepts

**Files:**
- Modify: `services/agent/wera_agent/schemas/llm_outputs.py:310-360` (`KEYWORD_LIMIT`, `KeywordList`)
- Modify: `services/agent/wera_agent/llm/prompts.py:~300` (`KEYWORDS_EXTRACT` ordering sentence)
- Test: `services/agent/tests/test_keyword_cap.py` (new)

**Interfaces:**
- Produces: `KEYWORDS_SENT: int` in `llm_outputs.py` — the schema's `maxItems`; `KeywordList.keywords` with `json_schema_extra={"maxItems": KEYWORDS_SENT}` and a `mode="before"` validator truncating to `KEYWORDS_SENT`.

- [ ] **Step 1: Find the cap.** Run the probe with `CAP=30`, `CAP=28`, `CAP=25` (`services/agent/.venv/bin/python ~/.claude/jobs/da72b521/tmp/probe_kw.py google/gemini-2.5-flash-lite 12`). Pick the largest cap with no 400 and 0 cut-offs. Expected: 25 works (measured), 33 fails.
- [ ] **Step 2: Write failing tests** in `test_keyword_cap.py`:
  - `test_schema_declares_max_items`: `KeywordList.model_json_schema()["properties"]["keywords"]["maxItems"] == KEYWORDS_SENT`
  - `test_overlong_reply_is_truncated_not_refused`: validating 40 keywords yields `len(out.keywords) == KEYWORDS_SENT`, first items kept in order
  - `test_checkable_terms_come_before_soft_skills_in_the_prompt`: the system prompt contains the ordering sentence
- [ ] **Step 3:** `pytest tests/test_keyword_cap.py -v` → FAIL.
- [ ] **Step 4: Implement.** Use `json_schema_extra`, not `Field(max_length=…)` (which refuses instead of truncating). Prompt sentence: checkable terms first, most important first, soft skills last, stop at the cap.
- [ ] **Step 5:** `pytest tests/test_keyword_cap.py tests/test_eval.py -v` → PASS; full suite `pytest -q` green.
- [ ] **Step 6: Verify live.** Probe 12 ads → 0 truncations. `wera eval` golden set: keyword recall ≥ the last live run (92%), `PASS_RECALL` 0.8 met.
- [ ] **Step 7:** SPEC row 3.75. **Stop for review; user commits.**

---

## Milestone 2 — Corpus on, decisions keep their ad

### Task 2: Decision snapshot migration (posting id + ad, with backfill)

**Files:**
- Create: `services/agent/migrations/versions/0036_decision_ad.py`
- Modify: `services/agent/wera_agent/db/models.py:234` (`DecisionRow`), `services/agent/wera_agent/services/store.py:~1742` (`_record_decision`)
- Test: `services/agent/tests/test_decision_ad.py` (new)

**Interfaces:**
- Produces: `DecisionRow.posting_id: int | None`, `DecisionRow.ad: str | None` — the ad trimmed to `wera().job_description_limit` chars, exactly as `fit._job_block(job, limit=…)` trims for `fit.score` (`nodes/fit.py:298`). Consumed by Task 8.

- [ ] **Step 1: Failing tests:** `test_a_decision_keeps_its_ad_trimmed_as_fit_score_trims` (len == `job_description_limit` for a long ad), `test_a_decision_keeps_its_posting_id`, `test_a_decision_on_a_job_with_no_description_stores_none`.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3: Implement** columns + `_record_decision` reading the job row it already has. Migration upgrade: add two nullable columns, then backfill `ad` from `jobs.data->>'descriptionMd'` (left-trimmed to the limit) and `posting_id` from `jobs.posting_id` for decisions whose job row exists (78 expected on the live account). Downgrade drops both. SQLite path as 0025 does.
- [ ] **Step 4:** tests PASS; `wera migrate` on local PG; `select count(*) from decisions where ad is not null` → 78 on live after the user runs migrate.

### Task 3 (ops): Switch on the corpus already built (M32–M37)

**Files:** `config/wera.yaml` (`crawler.enabled`, `matcher.mode`, `search.corpus_first`, `lifecycle.from_corpus`), `WERA system/SPEC.md` (3.61 wording: harvest on by default), `docs/wiki/Runbooks.md`.

- [ ] **Step 1:** `wera crawl once --limit 20`, then `wera crawl status` → postings > 0, no 429 storms.
- [ ] **Step 2:** `crawler.enabled: true`; start `wera crawler`. First fill of 15 SmartRecruiters boards may take ~2 h (1 req/s, up to 500 new details per board) — leave it running; `wera harvest` once.
- [ ] **Step 3:** `matcher.mode: shadow`; `wera match compare` → recall ≥ 98% on the user's account. Below that: stop and report which postings were missed (no tuning in this plan).
- [ ] **Step 4:** Check whether matcher mode / `corpus_first` can be set per account. If not, add `matcher.accounts: [<id>]` allowlist read where `matcher.mode` and `search.corpus_first` are read (one helper `corpus_on_for(account) -> bool`, test `test_corpus_mode_is_only_for_listed_accounts`).
- [ ] **Step 5:** corpus mode + `corpus_first` + `lifecycle.from_corpus` for the user's account; one corpus-first search vs one live search on the same profile → corpus finds ≥ live.
- [ ] **Step 6:** SPEC row 3.76 (+3.61 correction). **Stop for review; user commits.**

---

## Milestone 3 — Remove quadratic and repeated work

### Task 4: `NearIndex` — near-duplicate lookup without recomputation

**Files:**
- Modify: `services/agent/wera_agent/domain/dedupe.py` (`collapse`, new `NearIndex`)
- Test: `services/agent/tests/test_dedupe_index.py` (new)

**Interfaces:**
- Produces: `class NearIndex` in `dedupe.py` with `add(job: Job) -> None` and `find(job: Job) -> Job | None` — same answer as `next(k for k in bucket if is_near_duplicate(k, job))`. Each job's `employer_key`, `normalise_title(bare_title(...))`, lowercased city and `parse_ms(first_seen)` computed once; candidates via `rapidfuzz.process.extract(..., scorer=fuzz.token_set_ratio, score_cutoff=NEAR_TITLE*100, processor=None)` within the (employer, city) bucket, then the `NEAR_WINDOW_MS` check, first in arrival order. Consumed by Task 5.

- [ ] **Step 1: Failing tests:**
  - `test_collapse_matches_the_old_pairwise_collapse`: for 20 random seeded batches (mixed employers, agency titles, cities, dates), new `collapse` output (ids, dedupe keys, merged sources) == a reference copy of today's `collapse` kept in the test file
  - `test_collapse_of_5000_jobs_from_one_employer_and_city_takes_under_2s`
- [ ] **Step 2:** run → FAIL (equivalence passes trivially only after implementation; the timing test fails now).
- [ ] **Step 3: Implement** `NearIndex`; `collapse` uses it.
- [ ] **Step 4:** tests PASS + `tests/test_intake_domain.py`, `tests/test_agency_dedupe.py` green.

### Task 5: Save and pass-merge use the index; `_copy_of` stops rescanning

**Files:**
- Modify: `services/agent/wera_agent/services/store.py:2264-2474` (`upsert_jobs`, `_copy_of`), `services/agent/wera_agent/graphs/intake.py:780-800` (`_Pass.same_as_saved`, `remember`)
- Test: `services/agent/tests/test_store_batching.py` (extend)

**Interfaces:**
- Consumes: `NearIndex` (Task 4).
- Produces: `_copy_of(job, by_company, row_for)` unchanged signature; `by_company` values become pre-normalised titles; candidates via `process.extract(..., scorer=fuzz.token_sort_ratio, score_cutoff=COPY_TITLE*100)` with the job's bare title computed once; `_Pass` holds a `NearIndex` instead of `saved_by_employer` lists.

- [ ] **Step 1: Failing tests:** `test_copies_found_are_the_same_as_before` (reference implementation in test, seeded batches), `test_700_new_jobs_against_2000_saved_for_one_employer_saves_under_3s` (today ~78 s extrapolated), `test_a_sighting_saved_in_round_one_merges_with_its_copy_in_round_three` (Review Focus 2).
- [ ] **Step 2:** run → FAIL. **Step 3:** implement. **Step 4:** PASS; `test_store.py`, `test_store_batching.py` green.

### Task 6: Save only kept jobs and near misses; one-off prune

**Files:**
- Modify: `services/agent/wera_agent/graphs/intake.py:865-873` (`_keeps_hidden`), `:1726` (`keep_hidden=not corpus` → `keep_hidden=False`)
- Modify: `services/agent/wera_agent/cli.py` (new `wera jobs prune-hidden [--dry-run]`), `services/agent/wera_agent/services/store.py` (new `Store.prune_hidden(dry_run: bool) -> int`)
- Test: `services/agent/tests/test_keep_hidden.py` (new)

**Interfaces:**
- Produces: `Store.prune_hidden(*, dry_run: bool) -> int` — deletes `status='hidden'` rows not matching `models.NEAR_MISS_SQL` and with no `decisions`, `applications` or `fit_reports` row; returns the count (deleted, or would-delete).

- [ ] **Step 1: Failing tests:** `test_a_watchlist_pass_without_the_corpus_saves_only_kept_and_near_misses`, `test_a_hidden_job_that_becomes_kept_is_saved_then`, `test_prune_keeps_near_misses_decisions_applications_and_scored_jobs`, `test_prune_dry_run_deletes_nothing`.
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS.
- [ ] **Step 5:** user runs `wera jobs prune-hidden --dry-run` (expect ~12,100) then the real run.

### Task 7: Waiting-list read and per-round setup — measure, then fix the confirmed cause

**Files:**
- Modify: `services/agent/wera_agent/graphs/intake.py:~950-1100` (`judge`), `services/agent/wera_agent/graphs/search_pipeline.py` (judging rounds)
- Test: `services/agent/tests/test_judge_setup.py` (new)

**Interfaces:**
- Produces: `judge(..., setup: JudgeSetup | None = None)`; `JudgeSetup` (dataclass in `intake.py`: `profile`, `settings`, `weights`, `model`, `cv`, `cv_fingerprint`) loaded once per search by `search_pipeline` and passed to every round.

- [ ] **Step 1: Root cause first.** Add Logfire spans around `jobs_needing_score`'s parts (row read, `_fit_rows`, `cv_fingerprint`, `cached_evidence` loop) and run `wera eval search-latency` on `wera_eval` plus one live search. Record which part holds the 8–26 s. Write the finding in the task notes; fix only that part.
- [ ] **Step 2: Failing tests:** `test_a_search_reads_cv_profile_and_settings_once` (counting store calls across 6 rounds), plus one test pinning the confirmed waiting-list cause.
- [ ] **Step 3:** implement `JudgeSetup` + the confirmed fix. **Step 4:** PASS; full suite green.
- [ ] **Step 5:** SPEC row 3.77; wiki `Caching-and-limits.md`. **Stop for review; user commits; restart dev.**

---


## Added 20 Dec

### Task 8: Database hygiene folded into Phase 2 (roadmap)

**Files:** `services/agent/migrations/versions/0037_search_path_and_fk_indexes.py`, `services/agent/uv.lock`.

- [ ] **Step 1:** Supabase advisors (`get_advisors` security + performance) → list the functions without a pinned `search_path` (`analytics.ts`, `analytics.num`) and the unindexed foreign keys (`applications…`).
- [ ] **Step 2: Failing test** `tests/test_migrations.py::test_0037_pins_search_path_and_indexes_foreign_keys` (on the Postgres path; skipped on SQLite as other Postgres-only migrations are).
- [ ] **Step 3:** migration 0037: `ALTER FUNCTION … SET search_path = ''` (or the schema the function needs) and `CREATE INDEX IF NOT EXISTS` for each FK the advisor names. Downgrade drops the indexes and resets the setting.
- [ ] **Step 4:** `uv lock --upgrade-package` Pillow, filelock, certifi, dnspython, orjson, the OpenTelemetry packages; full agent suite green.
- [ ] **Step 5:** advisors re-run → those findings gone.

### Task 9: Open minor findings (Phases 1 and 3) and small breakages

One test per fix, RED→GREEN, each a line in the ledger:
- Landing: the page's `main` wraps only the hero, the footer sits in a section (P1 #8) → one `main`, a `footer` landmark.
- Onboarding roles step: the sticky Continue bar ignores the iPhone safe area (P1 #10) → `pb-[max(0.75rem,env(safe-area-inset-bottom))]`.
- Sign-in mode links drop the `email` and `field` someone arrived with (P1 #11) → carried on the mode links.
- `signupHref` used only by tests (P1 #13) → used by the landing forms' fallback links, or removed.
- Review keyword highlights: "in your master CV" back to a dashed underline (P3 M1).
- Learn next secondary button shadow invisible on the night card (P3 M4) → `shadow-hard-accent`.
- `GET /api/letter/master` answers 404 when there is no master letter → 200 `null`, so the console stays clean.

M2 (seen on show) and M3 (selection across widths) went with the two-pane's removal.

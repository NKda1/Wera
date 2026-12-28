# Phase 4: per-account evals and live measurement — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A search returns in under 4 minutes for one user and stays under ~2.5 minutes in a 1,000-user morning rush, by removing work (quadratic loops, wasted model calls, per-user board reads) rather than adding agentic steps.

**Architecture:** Five milestones, each stopping for the user's review (the user commits). M1 caps the keyword list in the schema. M2 switches on the corpus that already exists (M32–M37) and starts keeping each decision's ad. M3 removes the quadratic and repeated work in merge/save/judge. M4 adds per-account golden evals with a change gate. M5 measures live against runs 413/416/417.

**Tech Stack:** Python 3.12 agent (`services/agent`, SQLAlchemy, Alembic, Pydantic, rapidfuzz 3.14, LangChain→OpenRouter), Postgres on Supabase, Redis (Upstash), pytest.

**Spec:** the user's 16 Dec scope (corpus on + per-account golden evals) plus this session's findings: `~/.claude/jobs/da72b521/tmp/sim/rush_sim.py` and `results.json` (rush simulation), `~/.claude/jobs/da72b521/tmp/probe_kw.py` (keyword probe), memory `wera-dec3-plan.md` (16 Dec entries).


> 20 Dec: Phase 4 of `docs/superpowers/plans/2026-12-19-launch-roadmap.md`. Tasks 1–3 are the 16 Dec plan's Tasks 8–10 (`~/.claude/plans/make-the-plan-using-modular-babbage.md` Milestones 4–5), renumbered, unchanged. Its Global Constraints and Review Focus (items 5 and the eval rules) apply. Task 4 is the whole-branch review for Phases 2 and 4 together.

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

## Milestone 4 — Golden evals per account

### Task 1: Labels and metrics

**Files:**
- Create: `services/agent/wera_agent/eval_accounts.py`
- Test: `services/agent/tests/test_eval_accounts.py` (new)

**Interfaces:**
- Consumes: `DecisionRow.ad`, `.posting_id` (Phase 2 Task 2, migration 0036).
- Produces: `labels(session) -> list[Labelled]` (`Labelled`: `account`, `job_id`, `family`, `positive: bool`, `ad`, `fit_total`); positive = gate-1/2 approve or in an application; negative = reject with `reason_code` in `{"not_my_field", "wrong_level"}`; `wrong_location`, `pay_too_low`, `applied_elsewhere` and rows without `ad` excluded. `auc(pos: list[float], neg: list[float]) -> float | None` (Mann–Whitney; None when < 5 negatives). `agreement(rows, bar: float) -> float`.

- [ ] **Step 1: Failing tests:** `test_reason_codes_map_to_labels`, `test_rows_without_an_ad_are_left_out`, `test_auc_is_one_when_every_approval_outranks_every_reject`, `test_auc_is_none_below_five_negatives`, `test_agreement_counts_positives_above_and_negatives_below_the_bar`.
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS.

### Task 2: `wera eval --accounts | --account <id> | --sample N` with budget and gate

**Files:**
- Modify: `services/agent/wera_agent/evaluate.py` (parser ~line 1700, scratch DB ~line 450), `services/agent/wera_agent/eval_accounts.py`
- Test: `services/agent/tests/test_eval_accounts.py`

**Interfaces:**
- Consumes: Task 1; `fit.score(session, job, cv, model=…)` as `evaluate.py:1253` calls it; existing golden-set runner for the golden guard.
- Produces: `run(accounts, *, max_usd: float = 1.0) -> AccountsReport` (per account and per role family: n, agreement, AUC fit, AUC CV-match ranking from `nodes/prefilter.py`, cost USD, seconds; `status="not enough data"` below 15 usable); `gate(baseline: AccountsReport, candidate: AccountsReport, golden_base, golden_new) -> GateResult(passed: bool, reasons: list[str])`.

- [ ] **Step 1: Failing tests:** `test_below_15_usable_reports_not_enough_data` (Review Focus 5), `test_budget_stops_scoring_at_max_usd`, `test_live_database_is_read_only` (writes raise), `test_report_contains_no_cv_or_job_text`, `test_gate_fails_when_a_family_drops_more_than_5_points`, `test_gate_fails_when_golden_agreement_falls`, `test_gate_passes_an_unchanged_model`.
- [ ] **Step 2:** FAIL. **Step 3:** implement; live read in a `SET TRANSACTION READ ONLY` session; scoring in `wera_eval`; budget counted from the eval's own `llm_calls`, not the account's week. **Step 4:** PASS.
- [ ] **Step 5:** `wera eval --account <user id> --max-usd 1` → report with 78 usable, AUC "n/a (<5 negatives)", golden guard shown.
- [ ] **Step 6:** SPEC row 3.78; wiki `CLI-reference.md`. **Stop for review; user commits.**

---

## Milestone 5 — Live measurement

### Task 3: Measure against runs 413 / 416 / 417 and re-run the rush simulation

- [ ] **Step 1:** User runs two searches (one first-of-day, one later). Query `intake_runs` (duration, per-phase `log` ms) and `llm_calls` (calls, failures, cost per search) as in this session's SQL.
- [ ] **Step 2:** Table: seconds per search, jobs shown, jobs scored, cost per search — before (413/416/417) vs after.
- [ ] **Step 3:** Put measured step times into `rush_sim.py` scenario "fixed+corpus" and re-run 100 / 1,000 / 5,000 users; confirm 1,000-user p95 ≤ 4 min.
- [ ] **Step 4:** Refresh the "WERA since 8 Dec" dashboard data (new fixed CSV snapshot) with the after-window. **Stop for review.**


### Task 4: Whole-branch review (Phases 2 and 4)

- [ ] **Step 1:** Fresh reviewer (most capable model) over the Phase 2 and Phase 4 working-tree diff, with both plans' Review Focus lists and ledgers.
- [ ] **Step 2:** One fix pass: each Critical/Important finding RED→GREEN, full suites green; minors to the ledger.

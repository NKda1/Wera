# More jobs per search, and evals that judge each account

16 Dec 2026. For the user's review. Nothing here is built yet.

## Why

Two things the user saw on 14–15 Dec:

1. **Searches show too few jobs for the time they take.** A site like Gradcracker lists thousands; a WERA
   search took 2–4 minutes and showed 8–19.
2. **The golden eval predates the SaaS plan.** It checks the scoring model against one person's hand
   scores on 20 fixed ads. With many accounts, "is the model good" has to mean "good for each account,
   and for every job type" ([[wera-all-job-types]]), not good for the demo CV.

### What the 14 Dec runs show

| Run | Channel | Took | Read | Result |
|---|---|---|---|---|
| run-416 | board search | 118 s | 30 queries, 180 results | 9 new jobs |
| run-417 | watchlist | 341 s | 13,919 postings | 735 rows saved, ~8 shown, 40 previews, the rest hidden |
| run-413 | board search | 235 s | 19 queries, 30 results | 19 new jobs |

Of the hidden rows: ~250 for an excluded word (Manager, Senior, Lead, Director, Principal, Staff — correct
for this profile), ~60+ for titles from the wrong boards (Cashier, Deli Production, Janitorial, Housekeeping),
a handful for place, 3 for the fit bar.

The shared corpus built in M32–M37 holds **0 postings**: `crawler.enabled`, `matcher.mode` and
`search.corpus_first` are all off, and the 03:30 harvest has not run. Every search still fetches live.

So jobs are not scarce. They are lost to (a) per-search live fetching, which sets the search's length,
(b) a scoring step that is paid per job and capped (`surface.max` 20, 100 scores a day), so only a slice is
ever shown, and (c) boards that don't fit the account.

## Goals

- A search returns in seconds, not minutes, once the corpus is warm.
- The person can see **every** open job that passes their hard filters, ranked by fit to their CV — hundreds,
  where there are hundreds — without each one costing a model call.
- Paid `fit.score` stays for the jobs most likely to matter: the top of the list, and any job the person opens.
- The golden eval measures the scoring model against each account's own decisions, per role family, and
  gates model, prompt and rubric changes on that.

## Non-goals

- Reading Gradcracker (or any aggregator) directly. It answers server requests with a Cloudflare check, and
  WERA never works around one (SRCH-22). Its routes in are below (Part B).
- Loosening the title filter, retagging boards and sharing posting-level work across accounts. Agreed as the
  next steps after this, not part of it.
- Any automatic change to prompts, models or config. Evals report and propose; a person changes `wera.yaml`.

## Anti-goals (a failure even if it works)

- A long list of jobs that are wrong for the person. Volume only counts after the hard filters.
- Unscored jobs that look scored. A ranked job shows its CV match, never a fit total.
- 10,000 accounts × hundreds of job rows each. The 11,207 hidden rows already slowed searches (SPEC 3.58).
- An eval that reads one account's CV or decisions into another account's report.

## Constraints

- The 100 scores a day, the weekly model budget ($1.50) and provider caps stay as they are.
- Supabase Postgres with RLS; accounts are isolated (`tenancy.py`). The corpus (`postings`, `companies`)
  is global by design.
- Verify on live runs, not demo mode ([[wera-test-live]]). Stop after each milestone for review; the user
  commits ([[wera-build-workflow]]).

---

## Part A — The corpus on, and a ranked list

### Approaches

1. **Switch the corpus on, and show a read-time ranked list from it** *(picked by the user, 16 Dec: levers
   1 + 2)*. Crawler and harvest fill `postings` once for everyone. A search reads the account's matches from
   the corpus (`corpus_first`), ranks every match by CV similarity from the stored vectors, and serves the list
   straight from `postings`. A job row is written only for jobs that are scored, opened or acted on.
2. **Switch the corpus on, and save the ranked list as preview rows.** Reuses the existing preview status
   (`preview_match`, `PREVIEWS_SHOWN = 100`) unchanged. Simple, but writes hundreds of rows per account per
   day — the row growth the anti-goals rule out.
3. **Keep live search, raise the caps.** More scores per search and per day. Costs scale with volume and
   searches stay slow. Ruled out.

**Picked: 1.** The preview UI is reused for display; only where the list comes from changes.

### Design

**A1. Corpus on, in shadow first.** Run `wera crawler` and `wera harvest` against live boards and APIs,
`matcher.mode: shadow`. Gate: `wera match compare` recall ≥ 98% against the live path on the user's account,
and a corpus-first search on the same profile finds at least what the live search found. Then
`matcher.mode: corpus` and `search.corpus_first: true` for the user's account (per-account switches exist).
Also confirm whether `harvest.enabled: true` in the shipped `wera.yaml` is intended (SPEC 3.61 says off by
default).

**A2. The ranked list.**
- Candidates: the percolator's matches for the account (title, place, age rules as today), then
  `filters.apply` — the same hard filters, so excluded words and seniority still hide jobs.
- Rank: cosine of the account's CV vector against each posting's `text_vec` (title vector as tie-break).
  Vectors already exist on postings; this is numpy over the candidates, no model call.
- Serve: the list is computed on read, cached per account in Redis for the day keyed by CV version and
  profile hash, and paged (50 a page). No job rows for listed postings.
- Materialise on touch: opening a listed job, scoring it, snoozing, hiding or approving writes its job row
  (with `posting_id`), as a preview is read today.
- Score: the top `surface.max` (20) new matches are scored automatically, inside the 100 a day; any other job
  is scored when opened. The list shows "Scored" or "CV match NN%" per row, never mixed on one scale
  (`domain/scoring.py` already keeps similarity off the fit scale).
- Count: the Jobs screen says how many open jobs match ("412 open jobs match your search"), so the person
  sees the volume even on page one.

**A3. Measured after A2**, on the user's account, live: seconds per search, jobs listed, jobs scored, cost per
search, against run-413/416/417.

---

## Part B — Gradcracker, the legitimate way

1. **Its email alerts.** The inbox channel already allowlists `gradcracker.com` (`config/senders.yaml`). The
   person subscribes; WERA reads the alerts as it reads LinkedIn's. No change needed beyond checking a live
   alert parses — a small task.
2. **Its employers as boards.** Each employer an alert names is looked up for its own ATS board
   (`board_discovery`, the M36 passes), and a confirmed board joins `companies` — read at the source with an
   exact posting date and a direct apply link, for every account. Built on `wera discover saved`, which
   already reads the boards named by saved jobs.

Not in scope: reading Gradcracker's site. Its terms have not been checked; if the user wants that route,
the terms come first (the SRCH-34 rule: a `terms_reviewed_on` date before any read).

---

## Part C — Golden evals per account

### How it works today

`wera eval` scores 20 fixed ads (`fixtures/golden/jobs.json`) against the demo CV and compares the totals with
one set of hand scores (`hand_scores.yaml`): agreement within ±1.5 (55% on the last live run; SPEC wants 80%),
fit-bar agreement (18 of 20), keyword recall, seconds and cost. It runs by hand, on a wiped scratch database.

### Approaches

1. **Decision sets: each account's own Gate 1/2 decisions become its eval set** *(my recommendation)*.
   Approvals and applications are "should be above the bar"; rejects coded `not_my_field` or `wrong_level`
   are "should be below". Other reasons (`wrong_location`, `pay_too_low`, `applied_elsewhere`) say nothing
   about fit and are left out. No extra work for users; it grows as they use WERA.
2. **Ask users to hand-score a few ads at onboarding.** Cleaner labels, but a chore nobody asked for, and
   one-off.
3. **Keep one global golden set, but one per role family.** Hand-written sets for finance, CS, health, etc.
   Covers job types, but still not any real account.

**Recommended: 1, with 3's fixed set kept as the CI baseline** (the current 20 ads stay: they run in demo
mode on every push and need no accounts).

### Design

- **Capture the ad at decision time.** Today `decisions.features` keeps title tokens, sub-scores, place,
  pay and source, but not the ad text, and the job row may not outlive a CV upload. Add the posting's
  `posting_id` and the description (trimmed as `fit.score` trims it) to the snapshot, so a decision can be
  re-scored by a new model later. Older decisions without text are left out.
- **What a run reports, per account and per role family:**
  - fit-bar agreement: share of "above" decisions the model scores ≥ `surface.min_fit`, and "below" ones it
    scores under;
  - ranking: the chance an approved job outranks a rejected one (AUC), for both the fit score and the CV
    match used in Part A — so the cheap ranking is measured too;
  - cost and seconds, as today.
- **Who counts:** accounts with at least 15 usable decisions (my call; tunable). Below that, an account is
  reported as "too few decisions".
- **Gate:** a model, prompt, rubric or routing change passes when overall fit-bar agreement doesn't fall and
  **no role family drops by more than 5 points** — the all-job-types rule as a test.
- **Where and how it runs:** `wera eval --accounts` (all eligible, or `--account <id>`, `--sample N`). Read-only
  on the live database; scoring writes go to the `wera_eval` scratch database as today. A live run is capped by
  its own budget (`--max-usd`, default $1) and never touches any account's weekly budget.
- **Privacy:** the report holds counts and scores by account id and role family only — no CV text, job
  text or names. Admin-only, like `/admin`.
- **Not automatic.** The eval proposes; a person changes `wera.yaml`. This is the bounded loop discussed on
  15 Dec, not self-modification.

---

## Milestones

| | Milestone | Size |
|---|---|---|
| M-A1 | Crawler + harvest live, matcher in shadow, compare gate, then corpus mode for the user's account | config + runbook, ops-heavy |
| M-A2 | Read-time ranked list, Redis cache, materialise on touch, Jobs screen count and paging | project |
| M-A3 | Live measurement against run-413/416/417 | small |
| M-B1 | Live Gradcracker alert parses through the inbox | small |
| M-B2 | Employers named in alerts → board discovery | small, on M36 |
| M-C1 | Decision snapshot keeps `posting_id` + ad text (migration) | small |
| M-C2 | `wera eval --accounts` with per-family report and gate | project |

Order: A1 → A2 → A3, with C1 alongside A1 (it only starts collecting). B and C2 after.

## Left to the builder

- The Redis key shape and page size for the ranked list.
- How "CV match" is shown (percent or bucket), within the rule that it never looks like a fit total.
- The AUC implementation and the eval report's file format (follow `data/eval/eval-<model>.md`).

## Calls made here, for the user to check

- Read-time list instead of saved preview rows (Part A, approach 1).
- Auto-score the top 20 new matches; everything else scored on open.
- Decision reasons that count as fit labels, and the 15-decision minimum.
- A role family may not drop more than 5 points under a change.
- Eval budget default $1 a run.

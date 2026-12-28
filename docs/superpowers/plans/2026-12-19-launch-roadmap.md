# WERA launch roadmap: new UI, fast search, then Stripe

## Context
Three streams of work need one order:
1. the launch UI redesign (spec `docs/superpowers/specs/2026-12-19-launch-ui-redesign-design.md`, canvas https://claude.ai/artifact/FVNzAe8t3XBGXL8fWKTXM1);
2. the stalled "Scale-Ready Search" plan (16 Dec, 5 milestones, never saved to a file);
3. the launch-blocker / security list from the same session.

The user wants:
- the front door first (Landing, Sign up / Sign in, Onboarding, wired to the existing backend and emails), so they can create an account for me to drive WERA with Chrome DevTools;
- every existing feature kept and restyled, even ones the mockups don't show;
- a fast, rush-proof job flow before Stripe, which comes last;
- tokens used carefully.

**Already done (checked 19 Dec, read-only):**
- The launch-readiness work is committed (`a55a16f`); `git status` shows only the new spec.
- Supabase is at migration **0035**, so 0031–0035 are live.
- The corpus has started: **11,152 postings**, `match_queue` = 0, `users` = 1.
- Email exists in the agent: `services/email_welcome.py`, `email/auth_templates.py`, `services/email.py`, `email/links.py`; the web side has `/auth/confirm`, `/auth/callback` and `lib/server/onboarding.ts`.

## How we save tokens (applies to every phase)
- **One roadmap now; one detailed plan per phase, written only when that phase starts** (writing-plans format, saved to `docs/superpowers/plans/`). No plan is written for work that may change.
- **Native execution:** I implement in-session. There is **one** fresh reviewer at the end of each phase, not one per task, and no exploration subagents (targeted reads by line range).
- **Start each phase in a fresh session** that reads only: this roadmap, the phase plan, the spec, and memory.
- **Chrome DevTools:** viewport screenshots as JPEG q50; full-page only when checking layout. Check overflow and heights with `evaluate_script` instead of screenshots.
- **Reuse:** extend the existing `lib/ui` components and backend functions named below; never re-derive what memory or the spec already records.
- **Stops:** each phase ends at a review stop. The user commits; I never commit or push.

## The order

### Phase 1 — Design foundation + the front door (first, unblocks my test account)
1. **Amend the spec** with:
   - (a) **"Nothing hidden":** an inventory, per redesigned screen, of every existing section, action and state (empty, loading, error, gates, banners, dialogs), each mapped to its restyled place.
   - (b) **Backend hookups for the front door:**
     - landing hero → `/login?mode=create&email&field`;
     - create → Supabase sign-up → confirmation email (`auth_templates.py`) → `/auth/confirm` → onboarding;
     - onboarding complete → welcome email (`email_welcome.py`);
     - Turnstile on create;
     - magic-link and reset modes kept.
2. **Tokens + primitives + dark pass** (spec milestone 1):
   - Files: `apps/web/app/globals.css` and `lib/ui/` (Button, Card, Chip, Pill, Tabs, SortSwitch, Field, AppNav, ScoreRing, SubScoreBar, Logo, a new DotShadow).
   - Every existing screen (Tracker, Settings and Admin included) picks up the look here, which is the "nothing hidden" baseline.
   - Dark versions drawn on the canvas for the user's OK.
3. **Landing + Sign in / Sign up** (`app/page.tsx`, `app/login/*`), wired as in 1(b). Check the email flow end to end on the live site.
4. **Onboarding, reordered (user decision, 19 Dec):**
   1. Sign up.
   2. Key details.
   3. Import CV.
   4. Master cover letter: optional, but recommended ("better results").
   5. WERA analyses the CV.
   6. **Roles you fit:** suggested families, each with a Strong / Good / Stretch label and evidence chips; the person ticks.
   7. Job QA (today's questions, minus the family question it replaces).
   8. Profile / persona built.

   Why this order: the most accurate persona for the search agents, which means fewer near misses and less model spend.

   Implementation:
   - New `STEPS` order in `app/(shell)/onboarding/_lib/steps.ts`: `details → cv → letter → roles → qa → profile`. Keep `OPTIONAL` correct: the letter is optional and recommended; the CV and profile stay required by `lib/server/onboarding.ts`.
   - Exactly which fields "key details" holds (proposed: name, where you're based, degree + graduation year; prefilled from the CV where it already exists via `ContactFound`) is confirmed in the Phase 1 plan.
   - New agent route suggesting families from CV titles + degree, using `domain/role_family.family_of` / `own_family` and `domain/degrees.families` (no model call). The label comes from how many CV lines back each family.
   - The landing "What did you study?" choice pre-ticks families.
5. **The user creates their test account for me.** The second account also runs the **two-account isolation test** (launch blocker 4): each account sees only its own CV, jobs, packs and export.

### Phase 2 — Fast, rush-proof search (the 16 Dec scale plan, trimmed to what's left)
- **M1:** keyword cap (`schemas/llm_outputs.py` KeywordList, maxItems = the largest cap Gemini accepts, ~25, truncate rather than refuse).
- **M3:**
  - NearIndex (`domain/dedupe.py`);
  - `_copy_of` / `upsert_jobs` (`services/store.py`);
  - save only kept jobs and near misses, plus `prune-hidden` (dry run first);
  - JudgeSetup, after measuring the waiting-list read.
- **M2, what's left:**
  - migration **0036_decision_ad** (with backfill);
  - shadow `wera match compare` ≥ 98%;
  - per-account corpus allowlist, then corpus-first on.
  The crawler fill is already done (11,152 postings).
- **Folded in, same area:**
  - migration **0037** pinning `search_path` on `analytics.ts` / `analytics.num`;
  - the two missing foreign-key indexes (`applications…`);
  - `uv lock --upgrade` for Pillow, filelock, certifi, dnspython, orjson and OpenTelemetry.

### Phase 3 — The rest of the app redesigned (spec milestones 3–4 + Upskills)
- **Jobs:** two-pane at ≥1280px.
- **Review pack and Master CV:** restyle.
- **Upskills:** Learn next + easiest win. "Find a free course" opens a web search link (`free <skill> course for beginners`), per the user's decision.
- **Tracker, Settings, Admin:** checked against the Phase 1 inventory.
- Each screen verified on the live test account (not demo mode), both themes, at 390 / 1280 / 1440.

### Phase 4 — Proof under pressure (scale plan M4 + M5)
- Per-account golden evals with the change gate (`eval_accounts.py`, `evaluate.py`).
- Live measurement against runs 413 / 416 / 417.
- Re-run the rush simulation and confirm the 1,000-user p95 is ≤ 4 min.
- Refresh the "WERA since 8 Dec" dashboard.

### Phase 5 — Launch hardening (mostly the user's switches)
- Supabase leaked-password protection, a dashboard switch for the user.
- Adzuna: get the commercial licence or turn it off.
- Careerjet: register the hosting server's IPs.
- Split the OpenRouter MCP key into its own workspace and budget.
- Final security re-check with the Supabase advisors.

### Phase 6 — Stripe (last)
Its own brainstorm → spec → plan, on top of the existing plans feature (migration 0035).

## Verification (per phase)
- `cd services/agent && .venv/bin/pytest -q` green.
- `pnpm -w typecheck` and the web tests green.
- Live check with Chrome DevTools on the test account (desktop + 390px, light and dark).
- Phase 1 also: the confirmation and welcome emails arrive, and the two-account isolation passes.
- Phase 2: keyword failures < 1%, search ≤ 4 min first of the day, save ≤ 5 s, matcher recall ≥ 98%.

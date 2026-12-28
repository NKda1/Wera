# Phase 3: the rest of the app redesigned — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Jobs (two-pane at ≥1280px), Review, Master CV and Upskills rebuilt to the canvas's Final* mockups, and
Tracker, Settings and Admin brought fully into the launch look, with nothing hidden and no behaviour change
except Upskills' new "Learn next" and "Your easiest win".

**Architecture:** Restyle in place with the Phase 1 primitives (`Button`, `cardClass`/`Card` tones, `Chip`,
`ChoiceChip`, `Tabs`, `ScoreRing`, `SubScoreBar`, `DotShadow`, `bg-dots*` utilities). Jobs gains a compact
`JobRow` list and a detail pane that reuses `JobCard` at ≥1280px; below that the current one-column list stays.
A guard test lists the old look's container classes and, by the last task, finds none under `app/(shell)`.

**Tech Stack:** Next.js 16.4.6, React 19.3, Tailwind v4, vitest, Playwright + axe.

**Spec:** `docs/superpowers/specs/2026-12-19-launch-ui-redesign-design.md` (screens: Jobs, Upskills, Review pack,
Master CV; the "nothing hidden (inventory)" amendment is the checklist). Mockups:
`https://claude.ai/artifact/FVNzAe8t3XBGXL8fWKTXM1` → `project/FinalJobs.dc.html`, `FinalUpskills.dc.html`,
`FinalReview.dc.html`, `FinalMasterCV.dc.html` (local copies in the session scratchpad
`artifact-files/755650e0-…/project/`).

## Global Constraints

- Nothing hidden: every row of the spec's inventory for a screen is present on the finished screen ("a row that is
  missing from a finished screen is a bug").
- No change to scoring, search, pack drafting, gates or what any button does, except Learn next and Your easiest win.
- Colours only through tokens (`ink`, `edge`, `accent`, `mint-*`, `amber-*`, `dot*`, `surface`); no hex in app code,
  so dark mode follows.
- `cn` has no tailwind-merge: never pass two conflicting utilities; choose conditionally or use `!`.
- Reduced motion: `motion-reduce:translate-none` on anything that moves (Tailwind v4 `translate`, not `transform`).
- Text 4.5:1 on its ground in both themes; dots only behind text that has a solid backing; dot fields `aria-hidden`.
- Touch targets ≥44px; no horizontal scroll at 390px.
- Copy: no "Gate 1/2" jargon (user, 19 Dec; the mockup's "Gate 1 · waiting for you" stays "Ready for you to review").
  "Never invents" stays an NB line.
- "Find a free course" = a web search link for `free <skill> course for beginners` (user, 19 Dec).
- The user does every git commit: no commit steps; record each task in the ledger instead.
- Verify on the live test account (`nigelmbithi@gmail.com`, password `WERA_TEST_PASSWORD` in `.env.local`), not demo
  mode, in both themes at 390 / 1280 / 1440. Stop `pnpm dev` for e2e and restart it after.

## Review Focus

1. Two-pane with 0 or 1 jobs, and after the selected job is approved, snoozed or rejected: the pane moves to the
   next job, or shows the empty state; it never shows a job that left the list.
2. Resizing across 1280px keeps the selected job, and never renders the same job's actions twice.
3. Learn next when `nextMoves` is empty, or its top term was just added to skills: the card hides or moves to the
   next term; it never offers to add a skill already listed.
4. Dark theme: the dark "Learn next" card, amber "Biggest gap" card and the three keyword highlight styles keep
   4.5:1 text.
5. 390px: long skill names, long job titles and the Review tabs wrap or scroll inside their own box, never the page.

---

### Task 1: The old-look guard

**Files:**
- Create: `apps/web/app/(shell)/legacyLook.test.ts`

**Interfaces:**
- Produces: `LEGACY` patterns and `legacyHits(dir: string): string[]` (file:line of each hit), used by every later task.

- [ ] **Step 1: Write the test.** `LEGACY = [/\bshadow-card\b/, /\brounded-card\b/, /\bborder border-line bg-surface\b/, /\bdisabled:opacity-\d+/]`.
  `legacyHits` walks `.tsx` files under a directory (skipping `*.test.*`). Tests: `it.each(["tracker","settings","admin","jobs","review","cv","upskills","onboarding"])("%s has none of the old look", dir => expect(legacyHits(dir)).toEqual([]))`.
- [ ] **Step 2: Run** `pnpm --filter web vitest run "app/(shell)/legacyLook.test.ts"`. Expected: FAIL, listing today's
  hits per folder (record the counts in the ledger; each later task turns its folders green).

### Task 2: Jobs header, cards and filters

**Files:** Modify `jobs/_components/JobsScreen.tsx` (header, notices), `SearchRun.tsx`, `ProfileCard.tsx`,
`LearningCard.tsx`, `FilterMenu.tsx`, `Previews.tsx`, `ScrollJump.tsx`; `jobs/_components/JobsScreen.test.ts` if present.

**Interfaces:** Consumes `cardClass`, `Pill`, `FilterChip`, `SortSwitch`.

- [ ] **Step 1:** Header as FinalJobs: badge ("Ready for you to review"), h1, the summary line (`shortlistSummary`), the
  three actions (Search now, Approve top N, paste a job) as `buttonClass` primary/secondary.
- [ ] **Step 2:** `RunPanel`/`SearchRun`, `ProfileCard`, `LearningCard`, the empty/capped states and `PreviewsSection`
  as `cardClass()` cards in their current places; the filter row as outlined chips (`FilterChip`) plus the sort
  select with a 2px `border-edge`.
- [ ] **Step 3:** Inventory check against the spec's Jobs table (every row present), then `legacyLook` for `jobs`
  except `JobCard.tsx` (Task 3). Expected: the remaining hits are only in `JobCard.tsx`.

### Task 3: Jobs two-pane at ≥1280px

**Files:**
- Create: `jobs/_lib/selection.ts` + `selection.test.ts`; `jobs/_components/JobRow.tsx`; `lib/ui/useMinWidth.ts`
- Modify: `JobsScreen.tsx` (list rendering), `JobCard.tsx` (a `detail` variant)
- Test: `e2e/jobs-two-pane.spec.ts`

**Interfaces:**
- Produces: `pickSelected(ids: string[], wanted: string | null, gone?: string): string | null` — `wanted` if still
  listed; else, when `gone` was the selection, the id after it (or before it if it was last); else the first; null
  when empty. `useMinWidth(px: number): boolean` (`useSyncExternalStore` on `matchMedia`, server snapshot false).
  `JobRow({ job, selected, onSelect })`. `JobCard` gains `variant?: "list" | "detail"` (detail: always expanded,
  `shadow-hard-xl`, actions in a mint footer as FinalJobs).

- [ ] **Step 1: Failing unit tests** in `selection.test.ts`: keeps a listed selection; after `gone="b"` in
  `["a","b","c"]`→`["a","c"]` picks `"c"`; `gone` last picks the one before; empty list → `null`; no selection → first.
- [ ] **Step 2:** Run; expect FAIL (module missing). Implement `pickSelected`; run; PASS.
- [ ] **Step 3: Failing e2e** `jobs-two-pane.spec.ts` at 1440×1000: the list shows rows (role `button` with
  `aria-pressed`) and one detail `article`; clicking the second row puts its title in the detail heading; Approve in
  the detail moves the pane to the next job; at 1024px there is no `aria-pressed` row and the job cards render as
  today; exactly one "Approve" button per job is visible at either width.
- [ ] **Step 4:** Implement: `JobsScreen` renders `JobRow`s (title, company · place, NEW/age tag, `ScoreRing sm`,
  selected row `bg-mint-100`) in a `cardClass` list and `<JobCard variant="detail">` beside it when
  `useMinWidth(1280)`; otherwise today's list. The detail pane is `sticky top-6` and scrolls inside itself
  (`max-h-[calc(100dvh-3rem)] overflow-y-auto`). Selection is kept by `pickSelected` across list changes and resizes.
- [ ] **Step 5:** e2e + unit PASS; `legacyLook` for `jobs` PASS; ledger.

### Task 4: Review list and pack

**Files:** Modify `review/_components/ReviewList.tsx`, `ReviewScreen.tsx`, `Documents.tsx`, `JobVsCv.tsx`,
`ReviewRail.tsx`, `OptimiseCard.tsx`, `CompanyPanel.tsx`, `DraftProgress.tsx`, `CvFileEditor.tsx`.
Create `review/_lib/highlight.ts` + test.

**Interfaces:** Produces `highlightClass(kind: "on" | "master" | "missing"): string` — `on`: `bg-mint-100 border-b-2
border-accent`; `master`: `bg-amber-50 border-b-2 border-amber-500`; `missing`: `bg-red-50 border-b-2 border-dotted
border-red-700`.

- [ ] **Step 1: Failing test** for `highlightClass` (the three strings above; dotted only for `missing`). Run FAIL;
  implement; PASS.
- [ ] **Step 2:** Pack header as FinalReview (status `Pill`, title, meta, `JobLinks`, the two actions, Discard kept);
  tabs with the outlined active tab (`Tabs`). Job vs CV: the keyword-match card (four counts, dotted match bar, the
  three-style legend), Job ad and Your CV as two `cardClass` cards using `highlightClass`; the rail's ATS score and
  sub-scores with `bg-dots-soft` tracks; keyword coverage card. No "Add to pack" button (spec).
- [ ] **Step 3:** List groups with `ScoreRing`; every inventory row present; `legacyLook` for `review` PASS; ledger.

### Task 5: Master CV

**Files:** Modify `cv/CvEditor.tsx`, `cv/_components/StrengthCard.tsx`, `UpgradeCvPanel.tsx`, `UpgradeDialog.tsx`,
`ImproveDialog.tsx`, `MasterLetterCard.tsx`, `RolesSection.tsx`, `SkillsEditor.tsx`, `PreviewPane.tsx`, `fields.tsx`.

- [ ] **Step 1:** StrengthCard: score in a `ScoreRing lg` box, weakest as an amber `Pill`, `SubScoreBar`s, the
  review panel inside `DotShadow tone="soft"`, the per-search table in a 2px `border-edge` frame.
- [ ] **Step 2:** Upgrade your CV: the four tiles as outlined buttons (`idle-disabled` look, no opacity fade) and
  "Improve with Luna" on a `bg-dots-soft` band; the CV numbers strip; the missing-tags notice on `bg-dots-amber`
  behind a solid text box; Edit details, letter card and skills-list gaps as `cardClass` sections.
- [ ] **Step 3:** Existing `StrengthCard.test.ts` and `MasterLetterCard` tests PASS; `legacyLook` for `cv` PASS; ledger.

### Task 6: Upskills, with Learn next and Your easiest win

**Files:**
- Create: `upskills/_lib/next.ts` + `next.test.ts`; `upskills/_components/LearnNext.tsx`, `EasiestWin.tsx`
- Modify: `UpskillsBoard.tsx` (stats row, filters, right column), `SkillCharts.tsx` (legend, "+ Add to skills"),
  `StartCard.tsx`, `AiSummary.tsx`, `GapTable.tsx`, `EducationCard.tsx`, `SummarySwitch.tsx`

**Interfaces:**
- Produces: `courseSearchUrl(term: string): string` =
  `https://www.google.com/search?q=` + `encodeURIComponent(\`free ${term} course for beginners\`)`;
  `learnNext(moves: NextMove[], added: ReadonlySet<string>): NextMove | null` (first move not added, by term,
  case-insensitive); `easiestWin(wins: QuickWin[], added: ReadonlySet<string>): QuickWin | null` (first win not
  `inSkills` and not added).
- Consumes: `useAddSkill` (its `added`, `request`, `confirm`), `nextMoves`, `quickWins` from `UpskillsReport`.

- [ ] **Step 1: Failing tests:** `courseSearchUrl("SQL")` ends with `free%20SQL%20course%20for%20beginners`;
  `courseSearchUrl("C++")` encodes `%2B%2B`; `learnNext` skips an added term (case-insensitive) and returns null for
  `[]`; `easiestWin` skips `inSkills: true` and added terms. Run FAIL; implement; PASS.
- [ ] **Step 2:** `LearnNext`: dark card (`bg-forest-900` ground, `bg-dots-dark` masked, `shadow-hard-accent`), the
  term, why ("Asked by N of M jobs"), "Find a free course" (`<a target="_blank" rel="noopener">`, says it opens a new
  tab), and "I already know it: add it to my skills" through `useAddSkill`. Hidden when `learnNext` is null.
  `EasiestWin`: card with term, "Quick win" tag, its CV line, "Add to skills". Hidden when null.
- [ ] **Step 3:** Board as FinalUpskills: title and description; period and family filters as `FilterChip`s; the
  four stats as cards, "Biggest gap" `cardClass("amber")`; main chart with the three-status legend and
  "+ Add to skills" on "In a CV line" rows; the right column (Learn next, Your easiest win) at ≥1280px, stacked below
  the stats under it. AI summary, donut, where-the-gap-is, education and the gap table stay below, restyled.
- [ ] **Step 4:** Existing Upskills tests PASS; `legacyLook` for `upskills` PASS; ledger.

### Task 7: Tracker, Settings, Admin and onboarding leftovers

**Files:** Modify `tracker/TrackerCard.tsx`, `TrackerBoard.tsx`, `TrackerList.tsx`, `settings/SettingsScreen.tsx`
(+ its cards), `admin/*`, `onboarding/*` hits; `app/globals.css` (`--shadow-card` removed once unused).

- [ ] **Step 1:** Replace every `legacyLook` hit in these folders with `cardClass`/primitives; the inventory rows for
  Tracker, Settings and Admin present.
- [ ] **Step 2:** Delete `--shadow-card` from `globals.css` when `grep -rn shadow-card app lib` finds nothing.
- [ ] **Step 3:** `legacyLook` PASS for every folder; web unit suite and typecheck PASS; ledger.

### Task 8: QA pass on the live site

- [ ] **Step 1:** Restart `pnpm dev`; sign in as the test account; for Jobs, Review (a pack), Master CV, Upskills,
  Tracker, Settings: JPEG q50 screenshots at 390 / 1280 / 1440 in light and dark; `scrollWidth ≤ innerWidth` by
  `evaluate_script` at each width.
- [ ] **Step 2:** Lighthouse accessibility on Jobs and Upskills ≥ 95; reduced motion: buttons don't move.
- [ ] **Step 3:** Stop `pnpm dev`; full e2e (`pnpm --filter web exec playwright test`); restart `pnpm dev`.
  Expected: all pass (a known slow test may need a solo rerun; say so if it does).
- [ ] **Step 4:** Final whole-branch review (superpowers code review), one fix pass, report to the user.

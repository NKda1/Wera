# Phase 1: design foundation and the front door — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** New design tokens and primitives across every screen, a redesigned Landing and Sign in / Sign up wired to the existing auth and emails, and onboarding reordered around a new "roles you fit" suggestion, so the user can create Claude's test account.

**Architecture:** The look lives in `apps/web/app/globals.css` tokens and `apps/web/lib/ui` primitives, so every existing screen restyles without its structure changing. The landing hero carries `email` and `field` to `/login?mode=create`, the create route carries `field` through the confirmation link to `/onboarding?field=…`. The agent gets one pure function (`role_family.suggest`) and one route (`GET /persona/suggestions`); no model call.

**Tech Stack:** Next.js 16.4.6, React 19.3, Tailwind v4 (`@theme`, `@utility`), vitest, Playwright; FastAPI + Pydantic, pytest; Supabase auth; Resend.

**Spec:** `docs/superpowers/specs/2026-12-19-launch-ui-redesign-design.md` (amended in Task 1). Roadmap: `docs/superpowers/plans/2026-12-19-launch-roadmap.md`, Phase 1.

## Global Constraints
- Brand: green `#007a3f`, Instrument Sans, JetBrains Mono for numbers, square corners (`--radius-*: 0px` stays).
- Outlines are `2px` ink (`--c-edge`); shadows are solid offsets, no blur: sm 3px, default 4px, lg 6px, xl 8px.
- Dot fields and dotted shadows are `aria-hidden`; dots never sit behind body text without a solid backing.
- Under `prefers-reduced-motion: reduce`: no press or lift movement.
- Text ≥ 4.5:1 on its ground in both themes; touch targets ≥ 44px (`min-h-11`); visible `focus-visible` outline kept.
- No horizontal scroll at 390px on any screen.
- Nothing hidden: every section, action and state a screen has today stays, restyled (Task 1's inventory is the checklist).
- Copy: "Never invents" stays an NB line, never a headline. Sample data on the landing is labelled "Sample jobs and scores, for illustration".
- No new auth methods; Turnstile stays on create and on the sign-in link.
- The user commits. Replace every "Commit" step with: stop, show the test output, offer the commit message.

## Review Focus
1. **A landing `field` or `email` that is missing, unknown or hostile** (`field=../x`, `email=<script>`): the sign-up page must render with the value dropped or escaped, and the confirmation link must carry only a known field id. Test in Task 6 (`signupHref`, `onboardingNext`) and Task 7.
2. **A CV with no titles the families recognise** (a nurse CV with only "Staff Nurse", an "Other" degree, an empty projects list): `suggest` returns what it found, possibly nothing; the roles step then shows every family unticked and can still continue. Test in Task 8 and Task 9.
3. **Someone who leaves onboarding and comes back** (after the CV, after the roles): the page reopens with the saved persona's families ticked, and the CV gate still decides when onboarding is over. Test in Task 9.
4. **The welcome email sent twice or to an unconfirmed address** after its trigger moves to the first profile save: once per account (`welcome_sent`), confirmed addresses only. Test in Task 10.
5. **Dark mode contrast on the new hard shadows and dots** (ink-on-ink edges, dots on dark surfaces): the dark `--c-edge` must read against `--c-surface` and `--c-mint-50`. Checked in Task 5 with `evaluate_script` contrast reads, and by the user on the canvas.

---

### Task 1: Amend the spec ("nothing hidden" inventory + front-door hookups)

**Files:**
- Modify: `docs/superpowers/specs/2026-12-19-launch-ui-redesign-design.md` (append two sections; close open questions 1–3)

- [ ] **Step 1: Write the inventory.** A section "Nothing hidden: inventory" with one table per screen: Landing, Sign in (all four modes + every `MESSAGES` key in `app/login/page.tsx` + `ResendForm`), Onboarding (all six steps, errors, busy states, "Skip for now"), Jobs, Upskills, Review pack, Master CV, Tracker, Settings, Admin, and the shell (AppNav desktop + phone bar, ShellStatus, CookieBanner, FeedbackButton, ThemeToggle, TranslateToggle, NoticeToast, Toast, every Dialog). Columns: `Today (section / action / state)` · `Restyled place` · `Phase`. Build the rows by reading each screen's top-level component; one row per section, action, empty/loading/error state, gate, banner and dialog.
- [ ] **Step 2: Write "Front-door hookups".** The flow, one line each: landing hero → `/login?mode=create&email=…&field=…` · create → `supabase.auth.signUp` with `emailRedirectTo=/auth/confirm?next=/onboarding?field=<id>` → confirmation email (Supabase send-email hook, `email/auth_templates.py`) → `/auth/confirm` → `/onboarding?field=<id>` · first profile save → welcome email (`services/email_welcome.py`, moved in Task 10) · Turnstile on create and link · reset and link modes unchanged.
- [ ] **Step 3: Close open questions 1–3** with the user's 19 Dec answers: (1) "Roles you fit" is its own step after the CV and letter and replaces the QA's family question; (2) Strong / Good / Stretch shown, with evidence; (3) "Find a free course" = web search link `free <skill> course for beginners`. Question 4 stays open until Task 5.
- [ ] **Step 4: Stop.** Show the diff; the inventory is the checklist for Tasks 2–4 and Phase 3.

### Task 2: Tokens, dot utilities and `DotShadow`

**Files:**
- Modify: `apps/web/app/globals.css`
- Create: `apps/web/lib/ui/DotShadow.tsx`

**Interfaces:**
- Produces: Tailwind colours `edge`, `edge-accent`, `edge-amber`, `dot`, `dot-soft`, `dot-amber` (so `border-edge`, `bg-dot` work); shadows `shadow-hard-sm|hard|hard-lg|hard-xl` and `-accent` / `-amber` variants of each; utilities `bg-dots`, `bg-dots-soft`, `bg-dots-amber`, `bg-dots-dark`, `mask-fade-r`, `mask-fade-b`, `mask-fade-t`, `mask-fade-br`.
- Produces: `DotShadow({ children, tone = "dots", offset = 14, className }: { children: ReactNode; tone?: "dots" | "soft" | "amber" | "dark"; offset?: 12 | 14 | 16; className?: string })`.

- [ ] **Step 1: Add the tokens** to `@theme inline` (`--color-edge: var(--c-edge)` etc.) and the values to `:root` / `:root.dark`, exactly the spec's table:

| | Light | Dark |
|---|---|---|
| `--c-edge` | `#0e1a14` | `#b9d7c4` |
| `--c-edge-accent` | `#007a3f` | `#63c58f` |
| `--c-edge-amber` | `#b87503` | `#d99a2b` |
| `--c-dot` | `#007a3f` | `#2c5c40` |
| `--c-dot-soft` | `#b9d7c4` | `#26312b` |
| `--c-dot-amber` | `#e3bd78` | `#4f3c17` |

- [ ] **Step 2: Add the shadows** in `@theme`: `--shadow-hard-sm: 3px 3px 0 var(--c-edge)`, `--shadow-hard: 4px 4px 0 var(--c-edge)`, `--shadow-hard-lg: 6px 6px 0 var(--c-edge)`, `--shadow-hard-xl: 8px 8px 0 var(--c-edge)`, and the same four with `--c-edge-accent` (`*-accent`) and `--c-edge-amber` (`*-amber`). Keep `--shadow-pop`; delete `--shadow-card` only after `grep -rn "shadow-card" apps/web` is empty.
- [ ] **Step 3: Add the `@utility` dot fields**: `bg-dots` = `radial-gradient(var(--c-dot) 1.5px, transparent 1.6px)` at `background-size: 9px 9px`; `-soft` / `-amber` swap the colour; `bg-dots-dark` uses 11px and `--c-dot`. `mask-fade-*` = `mask-image: linear-gradient(to <dir>, #000, transparent)`.
- [ ] **Step 4: Write `DotShadow`**: a `relative` wrapper, an `aria-hidden` absolutely positioned block (`inset-0`, `translate-x/y` = `offset` px, the tone's dot utility), then `children` in a `relative` layer on top. No pseudo-elements.
- [ ] **Step 5: Verify.** Run `pnpm -w typecheck` and `pnpm --filter web build`. Expected: both pass; `grep -c "shadow-hard" apps/web/.next/static/css/*.css` > 0.

### Task 3: Restyle the interactive primitives

**Files:**
- Modify: `apps/web/lib/ui/Button.tsx`, `Card.tsx`, `Chip.tsx`, `Pill.tsx`, `Tabs.tsx`, `SortSwitch.tsx`, `Field.tsx`, `ChipInput.tsx`
- Test: `apps/web/lib/ui/primitives.test.ts`

**Interfaces:**
- Produces: `buttonClass(variant, className)` unchanged in signature; `cardClass(tone: CardTone = "default", className?: string): string` and `type CardTone = "default" | "accent" | "amber" | "focus"`; `Card` gains `tone?: CardTone`.

- [ ] **Step 1: Write the failing test** `primitives.test.ts`:
```ts
it("buttons have an ink outline and a hard shadow, except ghost", () => {
  for (const v of ["primary", "secondary", "dark", "danger"] as const) {
    expect(buttonClass(v)).toMatch(/border-2/);
    expect(buttonClass(v)).toMatch(/shadow-hard\b/);
  }
  expect(buttonClass("ghost")).not.toMatch(/shadow-hard/);
});
it("buttons press in and drop motion under reduced motion", () => {
  expect(buttonClass()).toMatch(/active:translate-x-1/);
  expect(buttonClass()).toMatch(/active:shadow-none/);
  expect(buttonClass()).toMatch(/motion-reduce:transform-none/);
});
it("card tones pick their shadow", () => {
  expect(cardClass()).toMatch(/shadow-hard-lg\b/);
  expect(cardClass("accent")).toMatch(/shadow-hard-lg-accent/);
  expect(cardClass("amber")).toMatch(/shadow-hard-lg-amber/);
  expect(cardClass("focus")).toMatch(/shadow-hard-xl\b/);
});
```
- [ ] **Step 2: Run** `pnpm --filter web test lib/ui/primitives.test.ts`. Expected: FAIL (`cardClass` not exported; classes missing).
- [ ] **Step 3: Implement.** Button: `border-2 border-edge shadow-hard`; hover `-translate-x-px -translate-y-px` + `shadow-[5px_5px_0_var(--c-edge)]`; active `translate-x-1 translate-y-1 shadow-none`; transition only `transform,box-shadow`; `motion-reduce:transition-none motion-reduce:transform-none`; disabled `shadow-none opacity-55`. Variant names unchanged (primary green, secondary surface, dark, danger, ghost without outline/shadow). Card: `border-2 border-edge` + tone shadow. Chip / Pill / SortSwitch / Tabs: 2px outlines, selected = `bg-accent text-white shadow-hard-sm`; active tab = surface tab with outline sitting on a `border-b-2 border-edge` rule. Field / ChipInput: `border-2 border-edge`, `focus:shadow-hard-sm-accent`, keep `focus-visible` outline.
- [ ] **Step 4: Run** the test, then `pnpm --filter web test` and `pnpm -w typecheck`. Expected: all PASS.

### Task 4: Restyle the shell and score primitives

**Files:**
- Modify: `apps/web/lib/ui/AppNav.tsx`, `ScoreRing.tsx`, `SubScoreBar.tsx`, `Logo.tsx`
- Test: `apps/web/lib/ui/primitives.test.ts` (extend)

**Interfaces:**
- Produces: `ScoreRing` keeps its props; `size` gains `"lg"` (84px, detail panes). `SubScoreBar({ label, score, weakest = false })`.

- [ ] **Step 1: Extend the test** with `subScoreFill(weakest: boolean): string` (exported from `SubScoreBar.tsx`): `expect(subScoreFill(false)).toBe("bg-accent")`, `expect(subScoreFill(true)).toBe("bg-amber-500")`; and `scoreBoxSize("sm") === "size-[52px]"`, `scoreBoxSize("lg") === "size-[84px]"` (exported from `ScoreRing.tsx`).
- [ ] **Step 2: Run** it. Expected: FAIL.
- [ ] **Step 3: Implement.** ScoreRing → score box: `border-2 border-edge shadow-hard-sm-accent`, mono numerals, sizes sm 52px / md 64px / lg 84px; keep the band colour as the border colour and the existing `aria-label`. SubScoreBar: outlined track (`border-2 border-edge`, `h-3`) with `bg-dots-soft` behind the fill; fill from `subScoreFill`. AppNav active item: `border-2 border-edge shadow-hard-accent`, its count inverted (`bg-ink text-surface`); phone bar layout unchanged. Logo: `LogoMark` in headers gets `border-2 border-edge shadow-hard-sm`.
- [ ] **Step 4: Run** `pnpm --filter web test`, `pnpm -w typecheck`, and `pnpm --filter web test:e2e layout.spec.ts phone.spec.ts a11y.spec.ts`. Expected: PASS. A failure that is only a changed pixel or class expectation is updated in the spec file; an overflow or a11y failure is fixed in the component.

### Task 5: Dark pass and review stop (milestone 1)

**Files:** none in the repo; the canvas https://claude.ai/artifact/FVNzAe8t3XBGXL8fWKTXM1 gets a "Dark tokens" page.

- [ ] **Step 1: Live check.** Start the web app against the live agent (not demo mode). With Chrome DevTools, light and dark, at 390 and 1280: Jobs, Review, Master CV, Upskills, Tracker, Settings, Admin. Per screen: one JPEG q50 viewport screenshot; `evaluate_script` for `document.documentElement.scrollWidth <= innerWidth`, and the contrast of `--c-edge` against `--c-surface` and `--c-mint-50` (≥ 3:1 for the outline as a UI component).
- [ ] **Step 2: Draw the dark versions** on the canvas page: Button (all variants), Card tones, chips, a score box, a SubScoreBar, the four dot fields, AppNav active item.
- [ ] **Step 3: Stop for review.** Show test output and screenshots; ask the user to approve the dark values (spec open question 4) and commit. Adjust the `:root.dark` values they reject before Task 6.

### Task 6: Landing page

**Files:**
- Create: `apps/web/lib/studyFields.ts`, `apps/web/lib/studyFields.test.ts`
- Modify: `apps/web/app/page.tsx` (split sections into `apps/web/app/_landing/*.tsx` if the file passes ~250 lines)

**Interfaces:**
- Produces:
```ts
export type StudyField = { id: StudyFieldId; label: string; families: RoleFamily[] };
export type StudyFieldId = "business" | "quantitative" | "computing" | "engineering" | "law" | "life-sciences" | "humanities" | "other";
export const STUDY_FIELDS: readonly StudyField[];
export function studyField(id: string | null | undefined): StudyField | undefined; // unknown → undefined
export function signupHref(email: string, field: string | undefined): string;    // "/login?mode=create&email=…&field=…", unknown field and blank email dropped
```
- `STUDY_FIELDS` (ids follow the agent's `domain/degrees.FAMILIES`; labels are what the chips say):

| id | label | families |
|---|---|---|
| business | Business, economics or finance | finance, consulting |
| quantitative | Maths, physics or statistics | quantitative, data |
| computing | Computer science or IT | software, data |
| engineering | Engineering | engineering |
| law | Law | legal |
| life-sciences | Life sciences or health | health |
| humanities | Humanities or social sciences | marketing, operations |
| other | Something else | (none) |

- [ ] **Step 1: Write the failing tests**: `signupHref("a@b.co", "law") === "/login?mode=create&email=a%40b.co&field=law"`; `signupHref("", "law") === "/login?mode=create&field=law"`; `signupHref("a@b.co", "../x") === "/login?mode=create&email=a%40b.co"`; `studyField("computing")?.families` equals `["software", "data"]`; `studyField("nope")` is `undefined`; every `families` entry is a key of the agent's role families (compare against the `RoleFamily` union via a typed const).
- [ ] **Step 2: Run** `pnpm --filter web test lib/studyFields.test.ts`. Expected: FAIL.
- [ ] **Step 3: Implement `studyFields.ts`.**
- [ ] **Step 4: Rebuild `app/page.tsx`** as FinalLanding on the canvas, keeping the two redirects (`!hostedMode()`, `currentAccount()`) and the footer `LegalLinks`:
  - dark hero `bg-[#0f2419]` with `bg-dots-dark mask-fade-b`; eyebrow "The job search tool for recent graduates"; h1 "Turn the CV you have into the one they're hiring for."; one sub-copy line;
  - a `<form method="get" action="/login">` with hidden `mode=create`, a radio group "What did you study?" (`name="field"`, `STUDY_FIELDS`, styled as chips), an email field (`name="email"`), submit "Find my matches", and a "Sign in" link. A GET form needs no client script and builds the same URL as `signupHref` (keep `signupHref` for the closing call to action link);
  - right column: sample job card (ScoreRing, four SubScoreBar, ATS before/after, Approve / Snooze as inert visuals) in `DotShadow`, and a "New since 08:00" list; caption "Sample jobs and scores, for illustration";
  - "Four things a job board can't do for you" (CV fit, Upskills, Speed, Every degree), "Three steps to your first matches" on a `bg-dots-soft` band, the NB line, the dark closing call to action.
- [ ] **Step 5: Verify.** `pnpm --filter web test`, `pnpm -w typecheck`, then DevTools at 390 / 1280 / 1440 in both themes: no horizontal scroll, submitting with "Law" and `a@b.co` lands on `/login?mode=create&email=a%40b.co&field=law`.

### Task 7: Sign in / Sign up, carrying `field` to onboarding

**Files:**
- Modify: `apps/web/app/login/page.tsx`, `apps/web/app/login/LoginForm.tsx`, `apps/web/app/auth/password/route.ts`
- Create: `apps/web/lib/onboardingNext.ts` (+ test in `apps/web/lib/studyFields.test.ts`)
- Test: `apps/web/app/auth/auth.test.ts` (extend)

**Interfaces:**
- Consumes: `studyField` (Task 6).
- Produces: `onboardingNext(field: string | null | undefined): string` → `"/onboarding"` or `"/onboarding?field=<known id>"`. `LoginForm` gains `email?: string` and `field?: string` props.

- [ ] **Step 1: Write the failing tests.** `onboardingNext("law") === "/onboarding?field=law"`, `onboardingNext("x") === "/onboarding"`, `onboardingNext(undefined) === "/onboarding"`. In `auth.test.ts`, a create POST with `field=law` calls `signUp` with `options.emailRedirectTo` ending `/auth/confirm?next=%2Fonboarding%3Ffield%3Dlaw`, and with `field=../x` ending `next=%2Fonboarding`.
- [ ] **Step 2: Run** `pnpm --filter web test app/auth lib/studyFields.test.ts`. Expected: FAIL.
- [ ] **Step 3: Implement.** The route reads `form.get("field")` and builds `emailRedirectTo` from `onboardingNext`. On error redirects (`back(...)`) keep `field` in the query so the form refills. The page reads `email` and `field` from `searchParams`, passes them to `LoginForm` (email as `defaultValue`, field as a hidden input, create mode only).
- [ ] **Step 4: Restyle** as FinalSignin: header with Logo and "Back to home"; `bg-dots-soft` ground; the form in a `Card` inside `DotShadow`; beside it (≥ md) the "New here? This is what your first session looks like" card with three numbered steps. Titles: signin "Welcome back", create "Create your free account" (+ terms line linking `/terms` and `/privacy`), reset and link keep theirs. Every `MESSAGES` entry and `ResendForm` stay, restyled; form controls use `Field` and `Button` classes.
- [ ] **Step 5: Verify** tests and typecheck pass; DevTools at 390 and 1280, both themes, all four modes plus `?error=exists`.
- [ ] **Step 6: Live email check.** On the hosted site, create an account with a fresh address from the landing hero (field "Business"): the confirmation email arrives with WERA's template; its link lands on `/onboarding?field=business` signed in. Ask the user for the inbox check; record the result for the Task 11 report.

### Task 8: Agent — suggest role families from the CV

**Files:**
- Modify: `services/agent/wera_agent/domain/role_family.py`, `services/agent/wera_agent/schemas/persona.py`, `services/agent/wera_agent/api/routes.py`
- Create: `apps/web/app/api/persona/suggestions/route.ts`
- Modify: `apps/web/lib/api.ts`, regenerate `apps/web/lib/contracts.gen.ts`
- Test: `services/agent/tests/test_role_family.py`, `services/agent/tests/test_persona.py`

**Interfaces:**
- Produces (Python):
```python
type Fit = Literal["strong", "good", "stretch"]
class FamilySuggestion(Model):   # schemas/persona.py
    family: RoleFamily
    label: str
    fit: Fit
    evidence: list[str]          # CV line titles, in CV order, each once
def suggest(cv: MasterCV) -> list[FamilySuggestion]   # domain/role_family.py; strong first, then good, then stretch; ties in FAMILIES order
DEGREE_FAMILIES: dict[str, tuple[str, ...]]           # degree family → role families; same mapping as the STUDY_FIELDS table in Task 6
```
- Produces (route): `GET /persona/suggestions` → `list[FamilySuggestion]`; `404 NOT_SEEDED` when there is no CV. Web: `api.personaSuggestions(): Promise<FamilySuggestion[]>`.
- Rules: each `experience` and `projects` role votes for `family_of(role.title)` (skip `OTHER`), evidence `role.title`; each `education` line votes for every role family its `degrees.families(e.degree)` maps to, evidence `e.degree`. A line counts once per family. Fit by the number of lines: **≥ 3 strong, 2 good, 1 stretch**.

- [ ] **Step 1: Write the failing tests** in `test_role_family.py`:
  - a CV with roles "Software Engineer Intern", "Backend Developer" and a "BSc Computer Science" → `software` strong with evidence `["Software Engineer Intern", "Backend Developer", "BSc Computer Science"]`, then `quantitative` and `data` stretch, each with `["BSc Computer Science"]` (the degree is in two degree families that both map to `data`; it still counts once);
  - "BSc (Hons) Economics and Finance" + a project "Equity Research Analyst" → `finance` good, then `quantitative`, `data`, `consulting` stretch;
  - "Staff Nurse" alone → `health` stretch;
  - "Shop Assistant" + "Diploma in Art" → `[]`;
  - the same title twice counts twice (two lines), the same degree line never counts twice for one family.
  In `test_persona.py`: the route answers 404 `NOT_SEEDED` with no CV, and a seeded account gets a list whose items have `family`, `label`, `fit`, `evidence`.
- [ ] **Step 2: Run** `cd services/agent && .venv/bin/pytest tests/test_role_family.py tests/test_persona.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `suggest`, `DEGREE_FAMILIES` (`business→finance,consulting`; `quantitative→quantitative,data`; `computing→software,data`; `engineering→engineering`; `law→legal`; `life sciences→health`; `humanities→marketing,operations`), the schema and the route next to `GET /persona/options` (reads the CV with `s.get_cv()`).
- [ ] **Step 4: Run** the tests. Expected: PASS. Then `uv run --project services/agent wera schemas && pnpm --filter web gen:contracts`, add the proxy route (`forward(req, "/persona/suggestions")`) and `api.personaSuggestions`, and run `pnpm -w typecheck` and `pnpm --filter web check:contracts`. Expected: PASS.

### Task 9: Onboarding in the new order

**Files:**
- Modify: `apps/web/app/(shell)/onboarding/_lib/steps.ts`, `steps.test.ts`, `OnboardingFlow.tsx`, `page.tsx`, `_components/JobPreferencesForm.tsx`
- Create: `apps/web/app/(shell)/onboarding/_components/DetailsStep.tsx`, `RolesStep.tsx`, `apps/web/app/(shell)/onboarding/_lib/roles.ts`, `roles.test.ts`

**Interfaces:**
- Consumes: `studyField`, `STUDY_FIELDS` (Task 6); `api.personaSuggestions`, `FamilySuggestion` (Task 8).
- Produces:
```ts
export type Step = "details" | "cv" | "letter" | "roles" | "qa" | "profile";
export const STEPS = ["details", "cv", "letter", "roles", "qa", "profile"] as const;
export const OPTIONAL: ReadonlySet<Step>; // letter, qa
export function initialTicks(s: FamilySuggestion[], field: StudyField | undefined, saved: RoleFamily[]): RoleFamily[];
```
- **Key details (decision for the user to confirm):** "What did you study?" (`STUDY_FIELDS` chips, pre-picked from `?field=`) and "Where are you based?" (the QA's country picker; pre-fills `answers.countries`). Held in state, saved with the persona at the roles step. No name (the CV carries it; `ContactFound` offers it) and no graduation year (the CV's education dates carry it; nothing stores it).
- `initialTicks`: `saved` if non-empty (a returning person), else strong + good suggestions ∪ the field's families, in `FAMILIES` order, each once.

- [ ] **Step 1: Write the failing tests.** `steps.test.ts`: `STEPS` equals the new order; labels `["Key details", "Your CV", "Your cover letter", "Roles you fit", "The job you want", "Your profile"]`; `nextStep("letter") === "roles"`, `nextStep("roles") === "qa"`; `OPTIONAL` has letter and qa, not details, cv, roles or profile. `roles.test.ts`: `initialTicks([software strong, data stretch], studyField("computing"), [])` → `["data", "software"]` in FAMILIES order (`data` before `software`); with `saved = ["legal"]` → `["legal"]`; with no suggestions and `studyField("other")` → `[]`.
- [ ] **Step 2: Run** `pnpm --filter web test "app/(shell)/onboarding"`. Expected: FAIL.
- [ ] **Step 3: Implement** `steps.ts`, `roles.ts`.
- [ ] **Step 4: Build the steps.** `page.tsx` passes `searchParams.field` through `studyField`. `OnboardingFlow` starts at `details`. `DetailsStep` sets `field` and `answers.countries`. The CV step is unchanged in behaviour. `RolesStep`, as FinalOnboarding: "What WERA read" panel in `DotShadow` (role and skill counts from the saved CV), one card per suggestion with a checkbox, fit label, evidence chips; stretch cards amber with a link "See what to learn on Upskills" (`/upskills`); every other family under "Other role families" unticked (so none is unreachable); a sticky bottom bar "N role families selected · Continue". Continue saves `api.putPersona(toPersona({ ...answers, families }))` and goes to `qa`; a fetch failure shows the error with every family listed unticked so the person can still go on. `JobPreferencesForm` gains `hideFamilies?: boolean`; onboarding passes `true`, Settings is unchanged. Restyle the step list as `ProgressSteps` with the new primitives.
- [ ] **Step 5: Verify** `pnpm --filter web test`, `pnpm -w typecheck`, and the Playwright `journeys.spec.ts` onboarding journey updated to the new order. Expected: PASS.

### Task 10: Welcome email on onboarding complete

**Files:**
- Modify: `services/agent/wera_agent/services/email_welcome.py`, `services/agent/wera_agent/services/accounts.py:73-79`, `services/agent/wera_agent/api/routes.py` (`put_profile`), `services/agent/wera_agent/email/welcome.py`
- Test: `services/agent/tests/test_email_welcome.py` (exists or create beside the other email tests)

**Interfaces:**
- Produces: `after_onboarding(session: Session, account: str) -> bool` in `email_welcome.py`: reads the account's `users` row; queues the send (same `after_commit` + `start`) only when `email_verified` is true and `welcome_sent` is unset. `after_sign_in` and its call in `accounts.ensure_account` are removed.

- [ ] **Step 1: Write the failing tests**: the first `PUT /profile` on a confirmed account queues one welcome; a second `PUT /profile` queues none (`welcome_sent` set); an unconfirmed account queues none; a confirmed sign-in alone (`ensure_account`) queues none; demo mode queues none.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_email_welcome.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** `put_profile` calls `after_onboarding(s.s, account)` after a successful save. Copy in `welcome.py`: intro "Your profile is saved and your first search is running. Here's what happens next:"; `STEPS`:
  - ("Check your shortlist", "Jobs fills as the search finishes. Each one has a fit score and the reasons behind it.")
  - ("Approve what fits", "You choose which jobs go ahead. WERA drafts the CV and letter for each one.")
  - ("See what to learn next", "Upskills shows the skills these jobs keep asking for that your CV doesn't show yet.")
  The first link goes to `/jobs` instead of `/cv`.
- [ ] **Step 4: Run** the full suite: `cd services/agent && .venv/bin/pytest -q`. Expected: PASS.

### Task 11: Test account, isolation test, phase review stop

- [ ] **Step 1: Full checks.** `cd services/agent && .venv/bin/pytest -q`; `pnpm -w typecheck`; `pnpm --filter web test`; `pnpm --filter web test:e2e`. All green.
- [ ] **Step 2: The user creates Claude's test account** from the live landing page and finishes onboarding. Confirm: confirmation email arrived (Task 7), welcome email arrived after the profile save (Task 10), `/jobs` opens on the first search's progress.
- [ ] **Step 3: Two-account isolation (launch blocker 4).** With a second account, via Chrome DevTools: each account sees only its own CV (`/cv`), jobs (`/jobs`), packs (`/review`), and its own data in the export (Settings → export). Also request the other account's application id directly (`/review/<id>` and `GET /api/applications/<id>`): expect 404.
- [ ] **Step 4: One fresh reviewer** (most capable model) reviews the whole Phase 1 diff against this plan and the spec's inventory.
- [ ] **Step 5: Stop.** Report tests, screenshots, email and isolation results; offer the commit.

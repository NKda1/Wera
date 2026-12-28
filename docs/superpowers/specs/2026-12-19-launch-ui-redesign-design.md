# Launch UI redesign: hard shadows and Ben-Day dots (19 Dec 2026)

Design canvas (private): https://claude.ai/artifact/FVNzAe8t3XBGXL8fWKTXM1, page **Final review**.
That page is the visual source of truth for this spec; the other pages are the options that were
not picked.

## Why
WERA is going to launch for recent graduates (see the 17 Dec positioning: CV fit first, Upskills as
market intelligence, speed, every industry). The current UI is clean but generic, and the landing
page sells features rather than the pitch. The user wants WERA to look launch-ready and "not like AI
slop": a look of its own that ties back to the brand story, the comic *How Sam Beat the Job Queue*.

## Goals
- One visual language across the landing page, sign-in and the app: hard offset drop shadows,
  2px ink outlines, Ben-Day dot fields, on the existing brand (green #007a3f, Instrument Sans,
  JetBrains Mono for numbers, square corners).
- A landing page whose main call to action is the sign-up, carrying the pitch.
- Seven screens redesigned as on the canvas: Landing, Sign in, Onboarding (roles you fit), Jobs,
  Upskills, Review pack, Master CV.
- Light and dark themes, phone to desktop, as today.

## Non-goals
- No change to scoring, search, pack drafting, gates or what any button does, except the two new
  pieces named under Onboarding and Upskills.
- No new auth methods. Sign-in stays email + password, magic link and Turnstile on create.
- Tracker and Settings are not redesigned here; they pick up the new primitives (buttons, cards,
  chips) for free and nothing else.
- The comic art is not used in the app or on the picked landing page.

## Anti-goals
- Anything removed from a screen without saying so. The mockups show the main content of each
  screen; every section the current screen has and the mockup doesn't show stays, restyled.
- Decoration that hides content: dots never sit behind body text without a solid backing.
- Motion for people who asked for less (`prefers-reduced-motion`).
- Copy that claims what WERA can't back. "Never invents" stays an NB line, not a headline.

## Approaches
Considered, for the whole redesign:
- **A. Restyle through the design system (picked).** New tokens and a handful of primitives in
  `apps/web/lib/ui` carry the look; screens change layout only where the canvas changes it.
  Trade-off: some screens look different without their structure changing, which is the point.
- **B. Rebuild each screen from the mockup HTML.** Fastest to match pixels, but it forks styling
  per screen and throws away tested components (JobCard, StrengthCard, JobVsCv…).
- **C. Theme toggle ("classic" / "comic").** Lets people opt out, but doubles every visual test
  and dilutes the launch look.

Per screen, the user picked from the canvas on 17 Dec: Landing **B** (product-led, dark),
Sign in **B** (centred card + first session), Onboarding **B** (roles you fit), Jobs **A** (list +
detail), Upskills **A** (demand chart + Learn next). Review pack and Master CV were added on
18 Dec as restyles of the current pages.

## The design system change

### Tokens (`apps/web/app/globals.css`)
| Token | Light | Dark | Used for |
|---|---|---|---|
| `--c-edge` | `#0e1a14` | `#b9d7c4` | 2px outlines and the neutral hard shadow |
| `--c-edge-accent` | `#007a3f` | `#63c58f` | selected/active shadows |
| `--c-edge-amber` | `#b87503` | `#d99a2b` | "look at this" shadows (biggest gap, notices) |
| `--c-dot` | `#007a3f` | `#2c5c40` | Ben-Day dots, strong |
| `--c-dot-soft` | `#b9d7c4` | `#26312b` | dots, quiet fields and bar tracks |
| `--c-dot-amber` | `#e3bd78` | `#4f3c17` | amber dots |

Shadows, replacing `--shadow-card: none`:
- `--shadow-hard-sm: 3px 3px 0 var(--c-edge)` (chips, score boxes, badges)
- `--shadow-hard: 4px 4px 0 var(--c-edge)` (buttons, tiles)
- `--shadow-hard-lg: 6px 6px 0 var(--c-edge)` (cards)
- `--shadow-hard-xl: 8px 8px 0 var(--c-edge)` (the one focus card on a screen)
- accent and amber variants of each as `*-accent` / `*-amber`.
`--shadow-pop` stays for menus and dialogs.

Dot fields, as utilities (Tailwind `@utility`):
- `bg-dots` (9px grid, 1.5px dot, `--c-dot`), `bg-dots-soft`, `bg-dots-amber`, `bg-dots-dark`
  (11px, for dark grounds).
- `mask-fade-*` helpers for dot fields that fade out (`mask-image: linear-gradient(...)`), used for
  corner accents and hero fields.
- The "dotted shadow" is a sibling block, not a pseudo-element: a wrapper `relative`, an
  `aria-hidden` dotted block offset 12–16px down-right, the card on top. Wrap it as a component
  (`DotShadow`) so screens don't repeat the markup.

The dark values above are my call and have not been drawn yet. The first milestone ends with a
dark-mode pass on the canvas for the user to approve.

### Primitives (`apps/web/lib/ui`)
- **Button:** `border-2 border-edge shadow-hard`; hover moves −1px and grows the shadow to 5px;
  active moves +4px with no shadow ("presses in"). Variants keep their names: primary (green),
  secondary (white), dark, danger, ghost (no outline, no shadow). Disabled: no shadow, 55% opacity.
  Transitions only on `transform` and `box-shadow`, removed under reduced motion.
- **Card:** `border-2 border-edge shadow-hard-lg`. A `tone` prop: default, `accent` (green shadow),
  `amber`, `focus` (xl shadow).
- **Chip / Pill / SortSwitch / Tabs:** 2px outlines; selected = filled green with `shadow-hard-sm`.
  Active tab = white tab with outline sitting on the 2px tab rule.
- **Field:** 2px ink border; focus draws `shadow-hard-sm-accent` instead of a ring. The visible
  focus outline required for keyboard users stays (`focus-visible`).
- **AppNav (sidebar):** the active item gets the outline and `shadow-hard-accent`; the Jobs/Review
  count on the active item inverts (ink fill, white text). The phone bar layout keeps working.
- **Score box:** the fit score in an outlined square (`7.4`), 52px in lists, 84px in detail, with
  `shadow-hard-sm-accent`; "fit · #1" below on a solid backing. This is a restyle of `ScoreRing`,
  which already draws the score in Jobs (`JobCard`, `JobsScreen`) and Review (`ReviewList`).
- **SubScoreBar:** outlined track with `bg-dots-soft` in the empty part; green fill, amber when the
  sub-score is the weakest.
- **Logo:** the W mark gets the 2px outline and `shadow-hard-sm` in headers.

## The screens

### Landing (`apps/web/app/page.tsx`, hosted mode only)
As **FinalLanding** on the canvas:
- Dark hero (`#0f2419`) with a fading dot field. Eyebrow badge "The job search tool for recent
  graduates", headline "Turn the CV you have into the one they're hiring for.", one line of
  sub-copy.
- Sign-up in the hero: "What did you study?" chips, an email field, "Find my matches". Submitting
  goes to `/login?mode=create&email=…&field=…`. The field choice is not saved before an account
  exists; onboarding reads it from the URL to pre-tick its question. "Sign in" next to it.
- Right: a sample job card (score box, four sub-score bars, ATS before/after, Approve / Snooze) on a
  dotted shadow, and a "New since 08:00" list. Both say "Sample jobs and scores, for illustration".
- "Four things a job board can't do for you": four outlined cards, numbered badges, dotted corners:
  CV fit (before/after line), Upskills (bar chart), Speed (timeline), Every degree (chips).
- "Three steps to your first matches" on a full dotted band, then the NB line.
- Closing call to action on dark with a dot field fading up; footer with Privacy and Terms.
- Self-hosted and signed-in people never see this page (unchanged redirects).

### Sign in (`apps/web/app/login/page.tsx`, `LoginForm.tsx`)
As **FinalSignin**: header with logo and "Back to home"; the page ground is `bg-dots-soft`; the
form is a white card on a dotted shadow; "New here? This is what your first session looks like"
card beside it with three numbered steps. Modes keep their routes:
- `signin`: "Welcome back", email, password, "Forgot password?", "Email me a sign-in link".
- `create`: same card, title "Create your free account", Turnstile, terms line; email pre-filled
  from the landing page.
- `reset` / `link`: same card, their current fields.

### Onboarding: roles you fit (`apps/web/app/(shell)/onboarding`)
As **FinalOnboarding**: "What WERA read" panel (from the imported CV) on a dotted shadow; role-family
cards with a checkbox, a fit label and evidence chips ("Group project → market sizing"); a
"Stretch" family flagged amber with a link to Upskills; a bottom bar "N role families selected ·
Find my first matches".

**This needs one new piece.** Today the families are ticked by the person in the QA step; nothing
suggests them from the CV. Build it as a suggestion with no model call:
- families from the role and project titles (`domain/role_family.family_of`, `own_family`) and the
  degree subject (`domain/degrees.families`);
- evidence = the CV line titles that produced each family;
- fit label from how many lines back it.
The person still ticks; nothing is saved until they continue. The thresholds for Strong / Good /
Stretch and where this sits among the existing steps (`qa → cv → letter → profile`) are open, see
the questions below.

### Jobs (`apps/web/app/(shell)/jobs`)
As **FinalJobs**:
- Header: gate badge ("Gate 1 · waiting for you"), "Today's shortlist", the date and new-count
  line, "Search now" and "Approve top 3".
- Filters: the one-line dropdowns from the 18 Nov job-filters spec, restyled as outlined chips,
  plus the sort select.
- **Layout change:** list + detail at ≥1280px. The list is compact rows (title, company · place,
  NEW/age tag, score box), the selected row tinted. The detail card (`shadow-hard-xl`) has tags
  (age, source, working pattern, salary when known), title, score box, the four sub-score bars, the
  quoted reason box with the gap line, ATS match, company brief, and Approve / Snooze / Open the ad /
  Reject. Below 1280px it stays one column: today's expanding `JobCard`, restyled.
- The search-run card, search profile card and "WERA noticed" card keep their place above the
  list, restyled as cards.

### Upskills (`apps/web/app/(shell)/upskills`)
As **FinalUpskills**:
- Title and description, then the period chips and role-family chips (existing filters).
- The stats row as four cards; "Biggest gap" amber.
- The main chart, "The skills that matter most in these jobs", keeps today's rule: ranked by
  importance (a job counts more the more poorly the CV matched it), the number is how many jobs ask.
  Legend: On your skills list / In a CV line, not your skills list / Not on your CV. Rows "In a CV
  line" get "+ Add to skills".
- New right column: **Learn next** (the top gap, why, "Find a free course", "I already know it:
  add it to my skills") on dark with a dot field, and **Your easiest win** (the existing easiest-wins
  data, top item).
- Everything else on today's board (AI summary, the donut, where-the-gap-is bars, education, the gap
  table) stays below, restyled.
- "Find a free course" needs a link source, see the questions below.

### Review pack (`apps/web/app/(shell)/review/[id]`)
As **FinalReview**, the same content restyled: status badge, title, meta, the two actions, tabs with
an outlined active tab. On the Job vs CV tab:
- keyword-match card with four counts and a dotted match bar;
- keyword highlights: on your CV = green underline, in your master CV but not this pack = amber
  underline, not in your CV = red dotted underline;
- job ad and CV as two cards;
- ATS score rail with dotted sub-score bars;
- keyword-coverage card.
The mockup's "Add to pack" button on master-CV keywords is left out: no such action exists today
(`OptimiseCard` only reports what the ATS optimiser reworded). It can come back as its own feature.

### Master CV (`apps/web/app/(shell)/cv`)
As **FinalMasterCV**, the same content restyled:
- CV strength: the score in a box, weakest badge amber, sub-score bars, and the review panel on a
  dotted shadow;
- the per-search table in an outlined frame;
- Upgrade your CV with the four tiles plus "Improve with Luna" on a dotted fill;
- the CV numbers strip;
- the missing-tags notice on an amber dot field;
- Edit details, the master cover letter and the skills-list gaps.

## Accessibility and quality
- Text 4.5:1 on its ground in both themes; dots only behind text that has a solid backing.
- Touch targets ≥44px; real buttons, links and labels (the mockups already follow this).
- Dot fields and dotted shadows are `aria-hidden`.
- Reduced motion: no press or lift movement.
- No horizontal scroll at 390px on any screen (checked on the mockups with Chrome DevTools).

## Milestones (stop after each for review; the user commits)
1. **Tokens + primitives + dark-mode pass**: tokens, dot utilities, `DotShadow`, Button, Card,
   Chip/Pill/Tabs/SortSwitch, Field, AppNav, score box, SubScoreBar. Draw the dark versions on the
   canvas for approval.
2. **Sign in + Landing.**
3. **Jobs** (two-pane at ≥1280px).
4. **Review pack + Master CV** (restyle only).
5. **Upskills** (Learn next and easiest win) **+ Onboarding** (role-family suggestion).
6. **QA pass:** Chrome DevTools on the live site, not demo mode: both themes, 390 / 768 / 1280 /
   1440, Lighthouse accessibility, reduced motion.

## Left to the builder
- Class names and how the utilities are split.
- The exact breakpoint for the Jobs two-pane (1280px proposed) and how the detail pane scrolls.
- Visual tests or snapshots, matched to how the repo tests UI today.

## Open questions for the user
Answered 19 Dec (launch roadmap, `docs/superpowers/plans/2026-12-19-launch-roadmap.md`):
1. **Onboarding placement:** "Roles you fit" is its own step after the CV and the cover letter, and
   replaces the QA's family question. The order is: key details → CV → cover letter (optional,
   recommended) → roles you fit → Job QA → profile.
2. **Fit labels:** Strong / Good / Stretch are shown, each with its evidence chips. Strong = three or
   more CV lines back the family, Good = two, Stretch = one.
3. **"Find a free course":** a web search link for `free <skill> course for beginners`.

Still open:
4. **Dark mode:** approve the dark token values once they're drawn (milestone 1, Phase 1 Task 5).

## Amendment, 19 Dec: front-door hookups
How the redesigned front door reaches the backend that already exists. Nothing here is a new auth
method.
- **Landing hero** is a plain GET form to `/login` with `mode=create`, `email` and `field` (the
  "What did you study?" choice, one of `business`, `quantitative`, `computing`, `engineering`, `law`,
  `life-sciences`, `humanities`, `other`). An unknown `field` or a blank email is dropped, never
  echoed.
- **Create** (`/auth/password`, intent `create`): Turnstile, then `supabase.auth.signUp` with
  `emailRedirectTo = /auth/confirm?next=/onboarding?field=<id>` (no `field` when it is unknown). Errors
  return to `/login` with the same `email` and `field`, so the form refills.
- **Confirmation email:** sent by Supabase through WERA's template (`email/auth_templates.py`); its link
  lands on `/auth/confirm`, which verifies the token on any device and redirects to
  `/onboarding?field=<id>`, signed in.
- **Onboarding** reads `field` to pre-pick "What did you study?" and to pre-tick role families.
- **Welcome email** (`services/email_welcome.py`): moves from the first confirmed sign-in to the first
  profile save (onboarding complete), confirmed addresses only, once per account (`welcome_sent`). Its
  copy changes to fit: the first search is running; check the shortlist, approve what fits, see what
  to learn next.
- **Sign-in link and reset** modes keep their routes (`/auth/magic`, `/auth/reset`,
  `/reset-password`), Turnstile stays on create and on the sign-in link.
- **Key details** (the first onboarding step) holds "What did you study?" and "Where are you based?"
  (the QA's country picker). Both are kept in the page and saved with the persona at the roles step.
  No name (the CV carries it) and no graduation year (the CV's education dates carry it).

## Amendment, 19 Dec: nothing hidden (inventory)
Every section, action and state each screen has today, and where it goes. **P1** = picks up the new
primitives in Phase 1 (same place, new look); **P1·L / P1·O** = rebuilt in Phase 1 (landing and sign
in / onboarding); **P3** = rebuilt in Phase 3 to the canvas. "Same place" means the layout is kept and
only the primitives change. This is the checklist for every restyle: a row that is missing from a
finished screen is a bug.

### Shell (every signed-in screen)
| Today | Restyled place | Phase |
|---|---|---|
| Sidebar `AppNav` (≥ lg): Jobs, Review, Master CV, Upskills, Tracker, Settings, with Jobs/Review counts (Admin is reached by URL, not the nav) | Same; active item outlined with the accent hard shadow, its count inverted | P1 |
| Phone header (< lg): sticky top bar with the W mark, nav, sign-out | Same layout, new primitives | P1 |
| Logo / LogoMark in the header | Outlined W mark with the small hard shadow | P1 |
| `ThemeToggle`, sign-out (`LogOut`) | Same place | P1 |
| `FeedbackButton` and its dialog | Same place; dialog keeps `shadow-pop` | P1 |
| `ShellNotices` / `NoticeToast` / `Toast` (good, attention, failure tones) | Same place; toast gets the outline | P1 |
| `DemoBadgeSlot` (demo mode badge) | Same place | P1 |
| `CookieBanner` | Same place, card primitive | P1 |
| `TranslateToggle` (job ads) | Same place | P1 |
| Every route's `loading.tsx` `Skeleton` | Same; skeleton blocks get the 2px outline | P1 |
| Every `Dialog` (menus and dialogs keep `shadow-pop`) | Same place | P1 |

### Landing (`app/page.tsx`)
| Today | Restyled place | Phase |
|---|---|---|
| Redirects: self-hosted → `/jobs`; signed in → `/jobs` | Unchanged | P1·L |
| Header: Logo, "Sign in" | Header: Logo, "Sign in" | P1·L |
| Hero: headline, sub-copy, "Create account", "Sign in" | Dark hero with "What did you study?", email, "Find my matches", "Sign in" | P1·L |
| "What WERA does": find, score, tailor, track, learn next (5 cards) | "Four things a job board can't do for you" (CV fit, Upskills, Speed, Every degree) + "Three steps to your first matches"; tracking named in the steps | P1·L |
| Closing line + "Create account" | Dark closing call to action | P1·L |
| Footer `LegalLinks` (Privacy, Terms) | Footer, unchanged links | P1·L |

### Sign in (`app/login`)
| Today | Restyled place | Phase |
|---|---|---|
| Modes: `signin`, `create`, `reset`, `link` with their headings and buttons | Same modes in the centred card; titles "Welcome back" / "Create your free account" / reset and link unchanged | P1·L |
| "← WERA" back link | "Back to home" in the header | P1·L |
| Every error and notice in `MESSAGES` (invalid, signin, create, confirm, reset, sent, link, mailer, ratelimit, busy, weak, exists, unconfirmed, resend, sent-confirm, invalid-email, sent-link, magic, bot) | Alert line at the top of the card, same wording | P1·L |
| `ResendForm` (after `confirm` / `unconfirmed`) | Inside the card, below the alert | P1·L |
| Turnstile widget (create, link) | Above the submit button | P1·L |
| Mode links: forgot password, sign-in link, create account, "I already have an account", "Sign in with a password" | Under the form, same targets | P1·L |
| `LegalLinks` | Card footer; create mode also gets the terms line | P1·L |
| (new) "New here? This is what your first session looks like" | Beside the card at ≥ md | P1·L |

### Onboarding (`app/(shell)/onboarding`)
| Today | Restyled place | Phase |
|---|---|---|
| Step list (`aria-current="step"`) | `ProgressSteps`, six steps | P1·O |
| QA step: every `JobPreferencesForm` question, "Continue", "Skip for now", per-question errors | QA step (5th), same questions minus families (moved to roles) | P1·O |
| (new) Key details: what you studied, where you're based | Step 1 | P1·O |
| CV step: file, paste, "Read my CV", "WERA read N roles and N skills", `ContactFound`, "Save this CV and continue" | Step 2, same | P1·O |
| Letter step: `MasterLetterCard`, "Skip for now" | Step 3, same | P1·O |
| (new) Roles you fit: suggestions, evidence, Stretch → Upskills, other families | Step 4 | P1·O |
| Profile step: "Build my profile", the proposal summary, "Save my profile and find jobs", first-search note toast | Step 6, same | P1·O |
| Error line (`role="alert"`) and busy buttons on every step | Same, every step | P1·O |
| Redirect to `/jobs` once onboarded | Unchanged | P1·O |

### Jobs (`app/(shell)/jobs`)
| Today | Restyled place | Phase |
|---|---|---|
| `NOT_SEEDED` → onboarding | Unchanged | P1 |
| Header actions: "Search now" (`SearchDialog` with places), "Approve top N" (confirm dialog), paste a job (`ImportDialog`) | Header: gate badge, "Today's shortlist", date and new count, same actions | P3 |
| `RunPanel` / `SearchRun`: progress, edit, "Cancel" running runs | Card above the list | P3 |
| `ProfileCard`: titles ("No target titles yet"), where, sites to approve/decline, edit dialogs ("Edit search profile", "Where to search", "Couldn't open your profile") | Card above the list | P3 |
| `LearningCard` "WERA noticed" with accept/dismiss | Card above the list | P3 |
| `FilterMenu`, `FilterChip`, `FacetGroup`, `SortSwitch` | Outlined filter chips + sort select | P3 |
| `JobCard`: score, sub-score bars, summary, description, `TranslateToggle`, links, menu, `PostPanel`, Approve / Snooze / Reject, `ReasonDialog` | Detail pane at ≥ 1280px; restyled `JobCard` below | P3 |
| `PreviewsSection` (near misses: read many, show more) | Below the list | P3 |
| Empty and capped states: find more, score cap message, "Go to Review", "Settings" | Below the list, same buttons | P3 |
| "You've applied for this before" dialog | Same | P3 |
| "Couldn't open the search" error | Same | P3 |
| `ScrollJump`, `Streamed` | Same | P3 |

### Review list and pack (`app/(shell)/review`)
| Today | Restyled place | Phase |
|---|---|---|
| List groups: Drafting, Needs your approval, Approved · ready to send, with `ScoreRing` | Same groups, score boxes | P3 |
| Pack header: status pill, title, meta, Approve, Request changes (dialog), Discard (dialog), `JobLinks` | Status badge, title, meta, two actions; discard kept | P3 |
| Tabs: Tailored CV, Job vs CV, Cover letter, Company (+ answers when present) | Tabs with an outlined active tab | P3 |
| `DraftProgress` "Drafting your pack" | Same | P3 |
| Missing ad: find the ad, paste it, `FullAdDialog` | Same | P3 |
| Tailored CV: `CvViewSwitch`, `CvPaper`, "Left out for this job" add/remove, `CvFileEditor` (YAML, reset dialog, errors) | Same | P3 |
| `JobVsCv`: Your CV, Job ad, keyword highlights | Two cards, three highlight styles | P3 |
| `ReviewRail`: Every line traced, Format checks, ATS score, ATS keyword coverage, Writing | Right rail, dotted bars | P3 |
| `OptimiseCard` with undo | Same | P3 |
| `CompanyPanel`: employer not named / learn about / what WERA learned / use it in the letter | Company tab | P3 |
| `LetterPaper`, `AnswerPack` | Same tabs | P3 |

### Master CV (`app/(shell)/cv`)
| Today | Restyled place | Phase |
|---|---|---|
| Title, Import (`ImportCvDialog`), Download, Preview (dialog), `SideMenu` | Same | P3 |
| `StrengthCard`: score, weakest, bars, "What WERA counted", write/rewrite review, errors | Score box, amber weakest, review on a dotted shadow | P3 |
| `Readiness`, CV numbers (`CvInsights`) | Numbers strip | P3 |
| `UpgradeCvPanel` + `UpgradeDialog` (write bullets, try again, add) | Four tiles + "Improve with Luna" on a dotted fill | P3 |
| `ImproveDialog` (Luna; "No scored jobs yet" state) | Same | P3 |
| Missing-tags notice | Amber dot field | P3 |
| Sections: details, `RolesSection` (experience, projects), education, `SkillsEditor` (add, reorder), languages, `LineChecks` | Edit details, restyled | P3 |
| `MasterLetterCard` (upload, replace, edit, cancel) | Same | P3 |
| `ContactFound`, `ProfileDiffDialog`, "A new CV: what about your jobs?" dialog | Same | P3 |
| `PreviewPane` (errors) | Same | P3 |

### Upskills (`app/(shell)/upskills`)
| Today | Restyled place | Phase |
|---|---|---|
| Title, description, period + family `Filters` | Same, as chips | P3 |
| `Stat` row | Four cards, "Biggest gap" amber | P3 |
| `StartCard` (add skills dialog) | Same | P3 |
| `SkillCharts`: "What these jobs ask for, against your CV", "Where the gap is", `StatusLegend` | Main chart with the three-status legend and "+ Add to skills" | P3 |
| (new) Learn next, Your easiest win | Right column | P3 |
| `AiSummary` (+ add dialog, errors), `SummarySwitch` | Below | P3 |
| `CoverageDonut`, `CategoryBars`, `DemandBars` | Below | P3 |
| `EducationCard` (programmes, qualifications) | Below | P3 |
| `GapTable` | Below | P3 |
| Empty: "No scored jobs in this window yet…" | Same wording | P3 |

### Tracker (`app/(shell)/tracker`)
| Today | Restyled place | Phase |
|---|---|---|
| Title, board/list views (`TrackerBoard`, `TrackerList`), sort | Same | P1 |
| Columns with drop zones, `TrackerCard` (note editing, empty note) | Same, card primitive | P1 |
| `MoveDialogs`: approve, discard ("Discard this pack?"), withdrawn, they said no, move | Same | P1 |
| Empty board | Same wording | P1 |

### Settings (`app/(shell)/settings`)
| Today | Restyled place | Phase |
|---|---|---|
| Appearance, Models, Privacy and spending ("Send contact details to the model?" dialog), Account | Same cards | P1 |
| The job you want (QA answers, edit), API keys, Job-alert inbox (`AlertsAddress`), Daily checks, Learn from your decisions, Language for job ads, Daily scoring limit, Scheduled job search, Scoring weights | Same cards | P1 |
| `PlanCard` "Your plan" | Same | P1 |
| `TwoStepCard` (enrol, cancel) | Same | P1 |
| `YourDataCard` (export, "Delete your account?") | Same | P1 |
| Testing ("Clear every job?") | Same | P1 |

### Admin (`app/(shell)/admin`)
| Today | Restyled place | Phase |
|---|---|---|
| Accounts (with `PlanControl`), Providers, Audit ("No admin actions yet.") | Same cards | P1 |
| `OpsCards`: Kill switches (`KillControl`), Forecast, Balances ("No check has run yet.") | Same | P1 |
| `BudgetControl` (save, clear) | Same | P1 |
| `FeedbackCard` ("No feedback yet.") | Same | P1 |

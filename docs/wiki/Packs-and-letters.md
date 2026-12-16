# Packs and letters

A **pack** is the set of documents for one application: a tailored CV, a cover letter, an ATS report, an answer pack, and (on a redraft) the optimiser's changes. WERA drafts it after the person approves a job (Gate 1) and waits for them to approve it (Gate 2). It never sends anything.

Code: `wera_agent/graphs/application.py`, `wera_agent/services/drafting.py`, `wera_agent/nodes/` (`analyse`, `tailor`, `letter_plan`, `letter_adapt`, `guard`, `ats`, `ats_optimise`, `answers`), `wera_agent/services/master_letter.py`, `wera_agent/services/cv_upgrade.py`.

## The application graph

One LangGraph thread per job (`job:{id}` for the local account, `job:{account}:{id}` for others), checkpointed in the app's Postgres beside the rows (`langgraph-checkpoint-postgres`). The two gates are `interrupt()` calls, so a pending decision survives a restart (REL-03).

```
gate1 ──approve──► tailor ► letter ► ats ► optimise ► answers ► ready ► gate2
  │  └─snooze──► snooze_wait ─┘                         ▲                │
  └─reject──► end                     (redraft only)    └─request changes┘
```

Each node marks its step (`applications.draft_step`: `cv`, `letter`, `ats`, `answers`) and commits on its own, so the Review screen shows progress and a crash resumes from the step it reached. On start-up, threads that stopped mid-draft are picked up (`resume_unfinished`); one waiting at a gate is left for the person. A pack with no thread at Gate 2 (a seeded pack, or a lost thread) is redrafted step by step by calling the same functions (`advance`, SPEC 3.41).

## Gate 1: approving a job

`POST /jobs/{id}/decision` with `approve`, `snooze` (1, 3 or 7 days) or `reject` (with a reason code). Approving:

- checks the job is still open first, for 8 seconds at most; a definite "gone" refuses with `JOB_CLOSED`;
- reads a preview in full first; one the full ad shows the filters would hide isn't approved (`HIDDEN_WHEN_READ`);
- for a job WERA has only a summary of (G1-09), makes **one lookup** for the employer's ad (unless one ran in the last day). Found, the job is read, re-scored and drafted from the ad. Not found, it drafts from the summary and the pack is marked `fromSummary`, which Review flags. Since 6 Dec approve never answers `FULL_AD_NEEDED`;
- creates an `Application` in `drafting` and returns; the pack is drafted in the background.

Every decision is recorded in `decisions` with a reason code and a snapshot of the job's features, and survives a CV upload or "Clear jobs" (MATCH-11). WERA learns from them (MATCH-12/13).

## Drafting, step by step

### 1. Analysis

`job.analyse` (fast tier), once per application: the job-description rubric — strategic context, role profile, and the scoring step's keywords regrouped into a matrix. The letter is written from it. A failure here doesn't stop the pack.

### 2. The tailored CV

- `cv.tailor` (select tier, 700 tokens, reasoning off) **returns bullet ids, not prose**. The wording is copied from the master CV in code, so the same job gives the same CV twice, and a line that drifted from what the person wrote can't be expressed.
- The CV mirrors the master: every role under Experience and every project under Projects, each once, in the master's order (6 Dec). Role headers, education and contact details come from the master CV, never from a model (TAIL-02).
- In code, after the call: `place_required` and `reconcile_skills` put the job's keywords the master CV backs into the skills line until coverage reaches `ats_threshold` (0.75), skills taken only from the master (TAIL-04); `fit_page` fits it to `cv_pages` (1) by dropping surplus lines, then skills.
- The profile at the top is the master's own summary. A master CV without one gets one WERA writes and guards (`summary.write`, writing tier), marked `generated` (TAIL-07).
- **Verbatim at save** (`Store._assert_verbatim`): a selected bullet that drifts by a character fails the save. Two exceptions are marked `composed` by WERA's code — the TAIL-07 profile and an optimiser rewrite — and both are still held to the lines they cite.
- **The citation guard** (`domain/guard.py:check_cited`, SPEC §8.5): every written line cites master-CV ids and must be carried by them — no skill, number or claim the cited lines don't hold. A failing line gets one `guard.repair` call (writing tier); if it still fails it is dropped and listed on the Review screen. A shorter honest CV beats a longer one.

The CV PDF is rendered in the agent by RenderCV 2.8 (Typst) from the pack's CV file, with a fixed timestamp so the same pack gives the same bytes (`GET /applications/{id}/cv.pdf`). The CV file can be edited as YAML on the Review screen (`/applications/{id}/cv-file`).

### 3. The cover letter

`nodes/tailor.py:write_letter` chooses how:

| Mode | When | How |
|---|---|---|
| **Master** | The account has saved a master cover letter | `letter_adapt.from_master`: one `letter.adapt` call (writing tier) adapts the person's own letter to this job — their voice and story kept, the old company taken out, this job's words and the one or two CV lines that best answer it brought in. One retry told why if it fails; fails twice → the paragraphs mode below. Never a worse letter in their name, never no letter |
| **Paragraphs** (default, `letters.mode: paragraphs`) | No master letter | A plan made in code (`nodes/letter_plan.py`): each paragraph's CV lines, verified employer quotes, keywords and word budget. Four `letter.paragraph` calls at once (`letters.workers`). A paragraph the guard fails is written again with the reason; one that fails twice is built from its own CV lines and flagged |
| **Single** | `letters.mode: single` (rollback and A/B only) | One `letter.write` call, guarded and repaired |

Rules every letter is held to (LTR-01…07):

- 150–230 words, 3–4 paragraphs. A letter under 150 words (written short, or cut short by the guard) is asked for once more with its count quoted; the longer attempt is kept. Length never fails a pack.
- The opening introduces the applicant (stage, field, focus) and why this company, in the post's own words, before any tool or stack.
- At least one company fact quoted **verbatim** from the post (`companyFact.quote`, checked by exact substring), and optionally a stated policy (`policyQuote`). An absent paragraph beats an invented policy.
- Every claim about the applicant cites CV ids; the claim check (`guard.claims`, scoring tier, one call a letter) cuts what the cited lines don't carry. With a master letter, the person's own paragraphs count as lines `ml-01`… and are held to what they say; a name from their old letter that this job, company and CV never mention is caught as a leftover.
- `letter_banned_phrases` in `config/wera.yaml` ("I am writing to express", "proven track record", …) trigger one rewrite, with the offending phrases quoted back.
- "Dear Hiring Team" unless the post names a person (LTR-05). An agency's post that doesn't name the employer is addressed to the hiring team and gets no company brief.

**The company brief** (LTR-07), on the person's click on Review: the post plus one About page from the employer's own site (robots.txt first, plain HTTP, at most one Serper search to find it), via `company.brief` (fast tier). Every item carries the words it rests on and is dropped if they aren't in its source. The letter may then quote one site fact, verified against the stored page.

### 4. The ATS check

Computed in code (`nodes/ats.py`), no model call: an ATS score 0–100 in five parts — keywords (45), shown in your work (20), aimed at this role (15), sections and format (10), length and density (10) — plus the best score the CV could reach and the keywords it backs but doesn't name (ATSC-07). Format lint on the files (ATSC-05/06), a "Job vs CV" view with each keyword's spans on both sides (ATSC-08), and a Writing card of suggestions such as weak openings or lines with no number (ATSC-09). Missing keywords the master CV doesn't back are reported as gaps "add only if true" and never retried.

### 5. The optimiser (redrafts only)

When the person asks for changes at Gate 2, `nodes/ats_optimise.py` (ATSC-10) runs after the ATS check. Each round measures the score, picks the post's keywords the master CV backs in a shown role but no shown bullet carries (required first, at most `optimise.max_targets` 5), and makes one `cv.optimise` call (optimise tier) to reword up to three bullets, each merging lines the CV already has. Every rewrite is checked in code — citation guard against its cited lines, no keyword or skill the cited lines don't carry, length, page estimate — and a refused one keeps its original. A round that doesn't raise the score is undone. At most `max_rounds` (2) and `max_calls` (2). The person sees each rewrite beside its original with Undo.

### 6. The answer pack

For Greenhouse jobs, the application form's questions are fetched (`?questions=true`, `sources/greenhouse.py`) and `answers.draft` (writing tier, reasoning low) drafts an answer per question, citing CV ids. Demographic, EEO, disability, veteran, criminal-record, salary, right-to-work and visa questions are never drafted: they say "Your answer needed" (ANS-02).

## Gate 2: review

The Review screen shows the CV with a source tag on every bullet, the letter, the ATS report, the format checks, and the job link. Actions:

- **Edit in place.** Saved as a new document version, marked "edited by you", and not re-checked by the guard: the person is the authority (G2-02).
- **Approve pack.** Sets the application to `approved` and unlocks downloads. The CV PDF comes from the agent; the letter PDF and both Word files are rendered by the web app (`apps/web/lib/server/export/`), which lints every PDF before handing it over.
- **Request changes** (a note). Redrafts from the CV step, with the optimiser.
- **Discard** (a reason). Recorded as a Gate 2 decision and learned from like a reject.

A pack drafted from a summary says so (G2-06), and while it waits for review offers **Find the full ad** (one lookup) and **Paste it**; either redrafts it from the ad. `wera packs from-summary` lists such packs.

After approval the person applies on the employer's site themselves and moves the application along the tracker (`submitted`, `interview`, `offer`, `rejected`, `withdrawn`).

## The master cover letter

Optional and recommended (6 Dec). The person uploads or pastes a letter they wrote (`PUT /letter/master`, `POST /letter/master/parse`, `DELETE /letter/master`); one row per account in `master_letter` (migration 0027).

It is read **in code, never by a model** (`services/master_letter.py`): the date, address blocks, greeting, sign-off and contact lines are taken off, contact details are scrubbed (PRIV-01), and the body is kept as paragraphs with ids `ml-01`…. A body under 300 characters is refused (`LETTER_TOO_SHORT`: not enough voice to learn); over 6,000 characters or 12 paragraphs is cut to size. With no master letter, letters are written from the CV alone.

`python -m wera_agent.evaluate letters-master` measures what it saves: see [Evals](Evals.md#letters-master).

## Upgrade CV

"Upgrade your CV" on the CV screen (M26, 7 Dec). The person writes a paragraph about a new role, a new project, or what a role or project left out; `POST /cv/upgrade` (task `cv.upgrade`, summary tier, 500 tokens) returns 2–5 bullets of at most 30 words, an optional context line and up to 8 skills (`services/cv_upgrade.py`). Everything is held to the paragraph and the CV in code (`llm_outputs.UpgradeReply`), and quantities appear only if the paragraph gives them.

**Nothing is saved by the call.** The proposal is staged into the editor's draft; the person edits it and saves the CV as an ordinary edit (`PUT /cv`), which then re-scores what the change affects. A request that can't be written for (a role not on the CV, missing dates, text outside 40–3,000 characters) is refused before any model call.

## Improve with Luna

"Improve with Luna" sits beside the four Upgrade starts on the CV screen (M49, 15 Dec): one pass over the whole master CV that makes every line shorter and stronger and works in the keywords the person's jobs ask for (`services/cv_improve.py`).

1. **Keywords** — `GET /cv/improve/keywords`, no model call. From the Upskills report over the scored jobs (with the profile's search titles, as the CV-strength card reads it): the terms the CV **backs** — quick wins (a line shows them, the skills list doesn't), then skills the list names — each with where it's shown, up to 15, kept by default; and the **gaps** (shown nowhere on the CV), up to 20, as a checklist "Tick only skills that are true for you" with none ticked.
2. **One call** — `POST /cv/improve` with `{gaps, skip}` (ticked gaps; backed terms unticked). Task `cv.improve`, summary tier (Luna), 3,500 tokens, no thinking. The prompt gets the CV with its line ids, the search titles, the CV's spelling (British or US, read in code) and the allowed keywords as untrusted data. Refused before any call (422) when the CV has no summary or bullets, or a ticked gap isn't on the list now.
3. **Held line by line in code** (`llm_outputs.ImproveReply`, `improved_line`): a rewrite must keep its id; add no number, percentage, date or amount its original doesn't have; name no employer, product, tool or technology the original doesn't (the role's own title and organisation are fine) except an allowed keyword; name no unticked gap in any case; be no longer than the original but for the keywords gained; and open with no weak phrase or cliché the original didn't have. A line that breaks a rule is **dropped** — its original stays — rather than the whole reply asked again; what was dropped is logged. Unchanged lines are left out. Each line's `keywords` are code's: the allowed terms it has that its original didn't. The skills list is tidied (deduplicated by name up to case, spaces, dots and hyphens; recased; reordered); only allowed keywords the list doesn't already name, in any spelling, may be added, and any skill the reply leaves out goes back on at the end. `unused` names the allowed keywords worked in nowhere.
4. **Review** — `ImproveDialog` shows each changed line before and after (words diffed), its keyword chips and an Accept checkbox (on by default), "Accept all", and "Stage N accepted".

**Nothing is saved by the call.** Accepted changes are staged into the editor's draft (`lib/cvImprove.ts` `applyImprove`), only where the draft still says what Luna read: a line edited since is left alone. The panel's staged list names it ("Improved 3 lines · skills tidied (1 added)") with a remove that puts each line back. "Update CV" saves it as an ordinary edit (`PUT /cv`). Demo mode answers deterministically (filler cut, a short trailing clause dropped, up to three allowed keywords added to the skills). `POST /api/cv/improve` counts against the web's per-account start limit and gets the slow-route timeout. Tests: `tests/test_cv_improve.py`, `lib/cvImprove.test.ts`, `e2e/improve-cv.spec.ts`.

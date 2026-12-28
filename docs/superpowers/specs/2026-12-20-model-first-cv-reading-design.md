# Model-first CV reading, and a first search from the CV just uploaded

20 Dec 2026. Short design (the user approved the direction: "both, go ahead … Model FIRST!").

## Why

On the live beta a finance CV (Oliver Bennett) was read by the rule-based reader (`domain.cv_extract`), which
was confident and wrong in eight places: the dissertation became a second degree, a bullet became a job
title, the school name sat in the degree field, "Leeds" was glued to a title, a bullet was cut in half, the
page footer became a bullet, "SAP S/4HANA" became two skills and the "Core Competencies" heading was glued
to a skill. The profile then copied the split skills. The user's ruling: no two CVs are alike, so the
model reads every upload.

The same account then started fresh on that CV, but the role families ticked for the previous CV (Software,
Data) survived, so the "first" search for the finance CV still brought Junior Data Analyst and Product
Analyst jobs. The user's ruling: the first search always comes from the CV just uploaded.

## Goals

1. Every upload (onboarding and Master CV import) is read by the model (`cv.parse`). The rule-based reader
   runs only when the model can't (no key, budget, outage), and the person is told to check every line.
2. The reader handles what broke: education notes (dissertation, modules, grade), page furniture
   (repeated name, "References available upon request", page numbers), bullets wrapped across lines, a
   location after a job title, skills with a slash ("SAP S/4HANA"), section headings that aren't skills.
3. Starting fresh on a new CV puts the account back where a new account is after its CV step: no search
   profile, no role families. It goes through "Roles you fit" → "The job you want" → "Your profile" → first
   search, all from the new CV. Other answers (countries, level, contract, deal-breakers) are kept: they
   describe the person, not the CV.

## Non-goals / anti-goals

- No change to the 18 Nov rule: an edit never deletes anything; only an import the person marks "start
  fresh" clears jobs (and that already exists).
- Contact details are still read in code from the raw text and never sent to a model (CV-06).
- Not a cross-check between the two readers (YAGNI); the rule-based reader is the fallback only.

## Approach (the user's choice, the only sensible one)

- `ParsedEducation.notes` (list of lines) → `Education.notes` bullets in `cv_build`; prompt rules for the
  cases above.
- `Store.parse_cv_text`: model first; on a model failure, the rule-based reader if it can read the CV,
  marked `CvProposal.readBy = "rules"`; else the model's error. `readBy` is `"model"` otherwise.
- `Store.put_cv(replace, fresh)`: after `reset_job_world`, delete the search profile and clear the persona's
  families. `onboarded()` is then false, so `/jobs` sends the person to onboarding, which resumes at
  "Roles you fit" (`resumeStep`: CV saved + answers saved → roles, so suggestions come from the new CV).
- Web: the CV step and the import dialog show "Read without AI — check every line" when `readBy` is rules;
  a fresh import on Master CV goes to `/onboarding`.

## Left to the builder

Copy, the exact fallback error codes, test names.

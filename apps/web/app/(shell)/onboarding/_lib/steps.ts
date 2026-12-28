// The first-run steps, in order (30 Nov; the QA first since 1 Dec, PRF-07). 6 Dec: "Your cover letter"
// between the CV and the profile. 19 Dec (launch roadmap, the user's order): key details first, then the
// CV and the letter, then "Roles you fit" suggested from the CV, then the QA (without its family question,
// which the roles step replaces), then the profile — the persona the search agents read is the most
// accurate this way. The letter and the QA stay optional and never part of the gate
// (`lib/server/onboarding.ts` asks only for a CV and a profile).
export type Step = "details" | "cv" | "letter" | "roles" | "qa" | "profile";

export const STEPS: readonly Step[] = ["details", "cv", "letter", "roles", "qa", "profile"];

export const STEP_LABELS: Record<Step, string> = {
  details: "Key details",
  cv: "Your CV",
  letter: "Your cover letter",
  roles: "Roles you fit",
  qa: "The job you want",
  profile: "Your profile",
};

/** The steps "Skip for now" can pass. The CV and the profile are what the app needs to run. */
export const OPTIONAL: ReadonlySet<Step> = new Set<Step>(["letter", "qa"]);

export function nextStep(step: Step): Step {
  return STEPS[Math.min(STEPS.indexOf(step) + 1, STEPS.length - 1)];
}

/** Where a returning person starts (19 Dec): after the CV once one is saved (the letter is next, and
 *  optional), and at "Roles you fit" once answers are saved. 20 Dec: roles rather than the QA, so a
 *  fresh start on a new CV (which clears the families, `Store._start_setup_again`) is suggested roles
 *  from that CV; families already saved stay ticked. Without a CV, from the start: key details are kept
 *  only on the page. */
export function resumeStep(saved: { cv: boolean; persona: boolean }): Step {
  if (!saved.cv) return "details";
  return saved.persona ? "roles" : "letter";
}

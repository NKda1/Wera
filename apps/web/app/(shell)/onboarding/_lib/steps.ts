// The first-run steps, in order (30 Nov; the QA first since 1 Dec, PRF-07). 6 Dec: "Your cover
// letter" between the CV and the profile — optional, like the QA, and never part of the gate
// (`lib/server/onboarding.ts` asks only for a CV and a profile).
export type Step = "qa" | "cv" | "letter" | "profile";

export const STEPS: readonly Step[] = ["qa", "cv", "letter", "profile"];

export const STEP_LABELS: Record<Step, string> = {
  qa: "The job you want",
  cv: "Your CV",
  letter: "Your cover letter",
  profile: "Your profile",
};

/** The steps "Skip for now" can pass. The CV and the profile are what the app needs to run. */
export const OPTIONAL: ReadonlySet<Step> = new Set<Step>(["qa", "letter"]);

export function nextStep(step: Step): Step {
  return STEPS[Math.min(STEPS.indexOf(step) + 1, STEPS.length - 1)];
}

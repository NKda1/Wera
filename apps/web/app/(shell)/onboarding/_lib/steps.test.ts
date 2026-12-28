import { describe, expect, it } from "vitest";
import { nextStep, OPTIONAL, resumeStep, STEP_LABELS, STEPS } from "./steps";

describe("onboarding steps (19 Dec order)", () => {
  it("asks key details, the CV, the letter, the roles, the QA, then builds the profile", () => {
    expect(STEPS).toEqual(["details", "cv", "letter", "roles", "qa", "profile"]);
    expect(STEPS.map((s) => STEP_LABELS[s])).toEqual(["Key details", "Your CV", "Your cover letter", "Roles you fit", "The job you want", "Your profile"]);
    expect(nextStep("letter")).toBe("roles");
    expect(nextStep("roles")).toBe("qa");
    expect(nextStep("profile")).toBe("profile");
  });

  it("lets the letter and the QA be skipped, nothing else", () => {
    expect([...OPTIONAL].sort()).toEqual(["letter", "qa"]);
  });

  it("picks up where a returning person left off", () => {
    // 19 Dec (beta): a reload sent people back to key details and their saved CV was read again.
    expect(resumeStep({ cv: false, persona: false })).toBe("details");
    expect(resumeStep({ cv: true, persona: false })).toBe("letter");
    // 20 Dec: at "Roles you fit", so a fresh start on a new CV is suggested roles from it (saved families stay ticked).
    expect(resumeStep({ cv: true, persona: true })).toBe("roles");
  });
});

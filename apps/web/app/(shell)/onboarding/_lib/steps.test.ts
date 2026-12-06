import { describe, expect, it } from "vitest";
import { nextStep, OPTIONAL, STEP_LABELS, STEPS } from "./steps";

describe("onboarding steps (6 Dec)", () => {
  it("asks for the cover letter between the CV and the profile", () => {
    expect(STEPS).toEqual(["qa", "cv", "letter", "profile"]);
    expect(STEPS.map((s) => STEP_LABELS[s])).toEqual(["The job you want", "Your CV", "Your cover letter", "Your profile"]);
    expect(nextStep("cv")).toBe("letter");
    expect(nextStep("letter")).toBe("profile");
    expect(nextStep("profile")).toBe("profile");
  });

  it("lets the letter be skipped, but not the CV or the profile", () => {
    expect(OPTIONAL.has("letter")).toBe(true);
    expect(OPTIONAL.has("qa")).toBe(true);
    expect(OPTIONAL.has("cv")).toBe(false);
    expect(OPTIONAL.has("profile")).toBe(false);
  });
});

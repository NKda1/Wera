import { describe, expect, it } from "vitest";

import type { RoleFamily } from "./contracts.gen";
import { loginHref, onboardingField, onboardingNext, STUDY_FIELDS, studyField } from "./studyFields";

// Every role family the agent knows (`schemas/persona.py` RoleFamily); a typo in STUDY_FIELDS fails here.
const FAMILIES: readonly RoleFamily[] = [
  "quantitative", "data", "software", "finance", "consulting", "legal", "marketing", "sales", "operations", "engineering", "health", "other",
];

describe("study fields (landing hero, 19 Dec)", () => {
  it("builds the sign-in page's links, carrying the email and a known field (20 Dec)", () => {
    expect(loginHref("create", { email: "a@b.co", field: "law" })).toBe("/login?mode=create&email=a%40b.co&field=law");
    expect(loginHref("create", { email: "", field: "law" })).toBe("/login?mode=create&field=law");
    // Phase 1 minor #11: "I already have an account" and "Email me a link" kept neither.
    expect(loginHref("signin", { email: "a@b.co", field: "law", next: "/jobs" })).toBe("/login?next=%2Fjobs&email=a%40b.co&field=law");
    expect(loginHref("link", { next: "/jobs" })).toBe("/login?mode=link&next=%2Fjobs");
  });

  it("drops a field it doesn't know", () => {
    expect(loginHref("create", { email: "a@b.co", field: "../x" })).toBe("/login?mode=create&email=a%40b.co");
    expect(studyField("nope")).toBeUndefined();
    expect(studyField(undefined)).toBeUndefined();
  });

  it("maps each field to role families", () => {
    expect(studyField("computing")?.families).toEqual(["software", "data"]);
    expect(studyField("other")?.families).toEqual([]);
    for (const f of STUDY_FIELDS) for (const fam of f.families) expect(FAMILIES).toContain(fam);
  });

  it("sends a new account to onboarding with its field, when the field is known", () => {
    expect(onboardingNext("law")).toBe("/onboarding?field=law");
    expect(onboardingNext("x")).toBe("/onboarding");
    expect(onboardingNext(undefined)).toBe("/onboarding");
  });

  it("takes onboarding's field from the link, else from the account, if known", () => {
    expect(onboardingField("law", "computing")).toBe("law");
    expect(onboardingField(undefined, "computing")).toBe("computing");
    expect(onboardingField("x", "nope")).toBeUndefined();
    expect(onboardingField(undefined, 42)).toBeUndefined();
  });
});

// 23 Nov (MATCH-04): the Review banner on a pack drafted from a summary, and the paste check.

import { describe, expect, it } from "vitest";
import { pasteProblem, summaryBanner } from "./fullAd";

describe("summaryBanner", () => {
  it("says how little the pack was built from, with its actions while it waits for review", () => {
    expect(summaryBanner({ fromSummary: true, summaryChars: 497, status: "ready_for_review" })).toEqual({
      text: "Built from a 497-character summary of the ad: the CV had little to tailor to and the ATS check little to check.",
      redraft: true,
    });
  });
  it("still says so once the pack is used, with nothing to redraft", () => {
    expect(summaryBanner({ fromSummary: true, summaryChars: 300, status: "submitted" })?.redraft).toBe(false);
  });
  it("a card with no ad at all says that", () => {
    expect(summaryBanner({ fromSummary: true, summaryChars: 0, status: "ready_for_review" })?.text).toMatch(/^Built from the job's title and company, with no ad/);
  });
  it("is absent for a pack drafted from the ad, or while redrafting", () => {
    expect(summaryBanner({ fromSummary: false, status: "ready_for_review" })).toBeNull();
    expect(summaryBanner({ fromSummary: true, summaryChars: 400, status: "drafting" })).toBeNull();
  });
});

describe("pasteProblem", () => {
  it("wants more than a summary", () => {
    expect(pasteProblem("  ")).toBe("Paste the ad first.");
    expect(pasteProblem("x".repeat(200))).toMatch(/^That's 200 characters/);
    expect(pasteProblem("x".repeat(201))).toBeNull();
  });
});

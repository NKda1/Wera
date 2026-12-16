import { describe, expect, it } from "vitest";

import { consentFromCookies, hasAnalyticsConsent, parseConsent } from "./consent";

// 15 Dec (M43): the cookie choice M46's PostHog waits for.
describe("consent", () => {
  it("reads only the two choices", () => {
    expect(parseConsent("analytics")).toBe("analytics");
    expect(parseConsent("necessary")).toBe("necessary");
    expect(parseConsent("yes")).toBeNull();
    expect(parseConsent(undefined)).toBeNull();
  });

  it("finds the choice among other cookies", () => {
    expect(consentFromCookies("sb-x=1; wera_consent=analytics; theme=dark")).toBe("analytics");
    expect(consentFromCookies("sb-x=1")).toBeNull();
    expect(consentFromCookies(null)).toBeNull();
  });

  it("is no consent on the server", () => {
    expect(hasAnalyticsConsent()).toBe(false);
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// 15 Dec (M46): PostHog runs cookieless until the person allows analytics, then switches to cookies;
// identifies by the hashed id; and nothing it sends carries a query string.

const ph = vi.hoisted(() => ({
  init: vi.fn(),
  set_config: vi.fn(),
  capture: vi.fn(),
  identify: vi.fn(),
  reset: vi.fn(),
  get_distinct_id: vi.fn(() => "anon-1"),
  get_property: vi.fn(() => "anonymous"),
}));
vi.mock("posthog-js", () => ({ default: ph }));

import { CONSENT_EVENT, setConsent } from "./consent";
import { beforeSend, identify, posthogConfig, resetAnalyticsForTests, startAnalytics, track, trackPageview } from "./analytics";

/** Just enough of a browser for `consent.ts` and `analytics.ts`: a cookie jar, storage and events. */
function fakeBrowser(cookie = "") {
  const target = new EventTarget();
  const store = new Map<string, string>();
  const doc = { cookie };
  vi.stubGlobal("document", doc);
  vi.stubGlobal("window", {
    location: { protocol: "https:", origin: "https://wera.test" },
    localStorage: { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => store.set(k, v) },
    addEventListener: target.addEventListener.bind(target),
    removeEventListener: target.removeEventListener.bind(target),
    dispatchEvent: target.dispatchEvent.bind(target),
  });
}

describe("PostHog in the browser", () => {
  beforeEach(() => {
    Object.values(ph).forEach((fn) => fn.mockClear());
    resetAnalyticsForTests();
  });
  afterEach(() => {
    resetAnalyticsForTests();
    vi.unstubAllGlobals();
  });

  it("starts nothing without a key", () => {
    fakeBrowser();
    expect(startAnalytics("")).toBe(false);
    expect(ph.init).not.toHaveBeenCalled();
    trackPageview("/jobs");
    expect(ph.capture).not.toHaveBeenCalled();
  });

  it("starts cookieless before consent, on the EU host, with everything optional off", () => {
    fakeBrowser();
    expect(startAnalytics("phc_key")).toBe(true);
    const [key, config] = ph.init.mock.calls[0];
    expect(key).toBe("phc_key");
    expect(config).toMatchObject({
      api_host: "https://eu.i.posthog.com",
      persistence: "memory",
      person_profiles: "identified_only",
      autocapture: false,
      capture_pageview: false,
      disable_session_recording: true,
      disable_external_dependency_loading: true,
      respect_dnt: true,
    });
  });

  it("starts with cookies when consent was already given", () => {
    fakeBrowser("wera_consent=analytics");
    startAnalytics("phc_key");
    expect(ph.init.mock.calls[0][1].persistence).toBe("localStorage+cookie");
  });

  it("switches to cookies on consent, and back to memory on a refusal", () => {
    fakeBrowser();
    startAnalytics("phc_key");
    setConsent("analytics");
    expect(ph.set_config).toHaveBeenLastCalledWith({ persistence: "localStorage+cookie" });
    window.dispatchEvent(new CustomEvent(CONSENT_EVENT, { detail: "necessary" }));
    expect(ph.set_config).toHaveBeenLastCalledWith({ persistence: "memory" });
  });

  it("sends a page view with the path only", () => {
    fakeBrowser();
    startAnalytics("phc_key");
    trackPageview("/jobs?q=secret#top");
    expect(ph.capture).toHaveBeenCalledWith("$pageview", { $current_url: "https://wera.test/jobs" });
  });

  it("identifies by the hashed id, once, and resets for another account", () => {
    fakeBrowser();
    startAnalytics("phc_key");
    identify("0123456789abcdef");
    expect(ph.identify).toHaveBeenCalledWith("0123456789abcdef");
    ph.get_distinct_id.mockReturnValue("0123456789abcdef");
    identify("0123456789abcdef");
    expect(ph.identify).toHaveBeenCalledTimes(1);
    ph.get_property.mockReturnValue("identified");
    identify("fedcba9876543210");
    expect(ph.reset).toHaveBeenCalled();
    expect(ph.identify).toHaveBeenLastCalledWith("fedcba9876543210");
  });

  it("sends upskill_opened from the browser", () => {
    fakeBrowser();
    startAnalytics("phc_key");
    track("upskill_opened");
    expect(ph.capture).toHaveBeenCalledWith("upskill_opened", undefined);
  });

  it("cuts every URL property to its path before sending", () => {
    const event = beforeSend({
      uuid: "u",
      event: "$pageview",
      properties: { $current_url: "https://wera.test/jobs?q=ana%40example.com", $referrer: "https://x.test/a?b=c", other: "keep?me" },
      $set_once: { $initial_current_url: "https://wera.test/login?next=/jobs" },
    } as never);
    expect(event?.properties).toMatchObject({ $current_url: "https://wera.test/jobs", $referrer: "https://x.test/a", other: "keep?me" });
    expect(event?.$set_once).toMatchObject({ $initial_current_url: "https://wera.test/login" });
    expect(posthogConfig("", false).api_host).toBe("https://eu.i.posthog.com");
  });
});

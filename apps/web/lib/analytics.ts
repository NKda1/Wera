// 15 Dec (M46): PostHog in the browser, for page views and the one step only the browser sees
// (`upskill_opened`). The funnel itself is sent by the agent (`analytics_events.py`), where an ad blocker
// can't drop it.
//
// Started only on hosted WERA with NEXT_PUBLIC_POSTHOG_KEY set (the root layout decides), and:
//   * cookieless until the person allows analytics: `persistence: "memory"` keeps nothing across page
//     loads, and `onConsentChange` switches to `localStorage+cookie` when they say yes (PECR, M43);
//   * `person_profiles: "identified_only"`, identified by `analyticsId` (sha256 of the account id, first 16
//     hex characters, the agent's `account_hash`), never an email;
//   * no autocapture, no session recording, no surveys, no feature flags, nothing loaded from PostHog's
//     CDN (`disable_external_dependency_loading`), Do Not Track respected;
//   * page views sent by hand on each App Router navigation, with the URL cut to its path: a query
//     string can carry a search term or a token.

import posthog, { type CaptureResult, type PostHogConfig } from "posthog-js";

import { hasAnalyticsConsent, onConsentChange, type Consent } from "./consent";

export const POSTHOG_EU_HOST = "https://eu.i.posthog.com";

/** The events the browser sends itself. Everything else is the agent's. */
export type BrowserEvent = "upskill_opened";

let started = false;
let unsubscribe: (() => void) | null = null;

/** Persistence for a consent state: nothing kept until the person says yes. */
export function persistenceFor(consent: boolean): "memory" | "localStorage+cookie" {
  return consent ? "localStorage+cookie" : "memory";
}

/** A URL without its query and fragment (`https://wera.app/jobs?q=x#a` → `https://wera.app/jobs`). */
export function stripUrl(value: unknown): unknown {
  if (typeof value !== "string" || !/^https?:\/\//.test(value)) return value;
  try {
    const url = new URL(value);
    return `${url.origin}${url.pathname}`;
  } catch {
    return value;
  }
}

/** Every URL-valued property cut to its path, before anything leaves the browser. */
export function beforeSend(event: CaptureResult | null): CaptureResult | null {
  if (!event) return event;
  for (const bag of [event.properties, event.$set, event.$set_once]) {
    if (!bag) continue;
    for (const [name, value] of Object.entries(bag)) {
      if (/url$|referrer$/i.test(name)) (bag as Record<string, unknown>)[name] = stripUrl(value);
    }
  }
  return event;
}

export function posthogConfig(host: string, consent: boolean): Partial<PostHogConfig> {
  return {
    api_host: host || POSTHOG_EU_HOST,
    persistence: persistenceFor(consent),
    person_profiles: "identified_only",
    autocapture: false,
    capture_pageview: false, // sent by hand per navigation (`trackPageview`)
    capture_pageleave: false,
    capture_dead_clicks: false,
    capture_heatmaps: false,
    capture_exceptions: false,
    capture_performance: false,
    rageclick: false,
    disable_session_recording: true,
    disable_surveys: true,
    disable_product_tours: true,
    disable_conversations: true,
    disable_web_experiments: true,
    disable_external_dependency_loading: true,
    advanced_disable_flags: true,
    respect_dnt: true,
    mask_personal_data_properties: true,
    before_send: beforeSend,
  };
}

/** Start PostHog once. Returns whether it is running. */
export function startAnalytics(key: string | null | undefined, host?: string | null): boolean {
  if (started) return true;
  if (!key || typeof window === "undefined") return false;
  posthog.init(key, posthogConfig(host || POSTHOG_EU_HOST, hasAnalyticsConsent()));
  started = true;
  unsubscribe = onConsentChange((choice: Consent) => {
    posthog.set_config({ persistence: persistenceFor(choice === "analytics") });
  });
  return true;
}

/** One page view, the path only. */
export function trackPageview(path: string): void {
  if (!started || typeof window === "undefined") return;
  posthog.capture("$pageview", { $current_url: `${window.location.origin}${path.split(/[?#]/)[0]}` });
}

/** The signed-in account, by its hashed id (never an email). */
export function identify(id: string | null | undefined): void {
  if (!started || !id) return;
  if (posthog.get_distinct_id() === id) return;
  // Another account signed in on this browser: start a fresh anonymous id rather than merge the two.
  if (posthog.get_property("$user_state") === "identified") posthog.reset();
  posthog.identify(id);
}

/** A browser-side event. Counts and flags only. */
export function track(event: BrowserEvent, properties?: Record<string, number | boolean | string>): void {
  if (!started) return;
  posthog.capture(event, properties);
}

/** Tests only: forget that PostHog was started. */
export function resetAnalyticsForTests(): void {
  started = false;
  unsubscribe?.();
  unsubscribe = null;
}

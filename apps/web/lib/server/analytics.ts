import "server-only";

import { createHash } from "node:crypto";

import { hostedMode } from "./env";

// 15 Dec (M46): PostHog's settings as the server reads them. NEXT_PUBLIC_POSTHOG_KEY is PostHog's public
// project key (a build arg, like Turnstile's site key); without it, or self-hosted, nothing is started.

export function posthogSettings(): { key: string; host: string } | null {
  const key = process.env.NEXT_PUBLIC_POSTHOG_KEY?.trim();
  if (!key || !hostedMode()) return null;
  return { key, host: process.env.NEXT_PUBLIC_POSTHOG_HOST?.trim() || "https://eu.i.posthog.com" };
}

/** The id PostHog knows an account by: sha256 of the account id, first 16 hex characters. The agent's
 *  `analytics_events.account_hash` is the same, so page views and the funnel events are one person. */
export function analyticsId(accountId: string): string {
  return createHash("sha256").update(accountId).digest("hex").slice(0, 16);
}

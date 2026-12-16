"use client";

import { usePathname } from "next/navigation";
import { useEffect } from "react";

import { identify, startAnalytics, track, trackPageview, type BrowserEvent } from "../analytics";

/** 15 Dec (M46): PostHog, started once, and a page view per App Router navigation. Rendered by the root
 *  layout only on hosted WERA with a project key (`lib/analytics.ts` says what it does and doesn't send). */
export function Analytics({ apiKey, host }: { apiKey: string; host?: string | null }) {
  const pathname = usePathname();
  useEffect(() => {
    if (startAnalytics(apiKey, host) && pathname) trackPageview(pathname);
  }, [apiKey, host, pathname]);
  return null;
}

/** The signed-in account's hashed id (`lib/server/analytics.ts`), from the app shell. */
export function AnalyticsIdentity({ id }: { id: string }) {
  useEffect(() => {
    identify(id);
  }, [id]);
  return null;
}

/** A browser-side event when this mounts (`upskill_opened` on the Upskills page). */
export function TrackOnMount({ event }: { event: BrowserEvent }) {
  useEffect(() => {
    track(event);
  }, [event]);
  return null;
}

"use client";

import { useEffect, useRef } from "react";

// 4 Dec: polling that never overlaps and rests while the tab is hidden. The Review list refreshed the
// whole page every 2 s with `setInterval`; each refresh took ~7 s, a new one replaced the one in
// flight, none finished, and a draft done in 20 s sat "halfway" while renders piled up on the agent.
// Here the next call is scheduled only once the last one has answered, and none is made while
// nobody can see the page.

export type Poller = { stop: () => void };

type Page = {
  hidden: () => boolean;
  onShown: (fn: () => void) => () => void;
};

const browserPage: Page = {
  hidden: () => typeof document !== "undefined" && document.visibilityState === "hidden",
  onShown: (fn) => {
    const listener = () => {
      if (document.visibilityState === "visible") fn();
    };
    document.addEventListener("visibilitychange", listener);
    return () => document.removeEventListener("visibilitychange", listener);
  },
};

/** Call `fn` every `everyMs` after the last call settled (answered or failed), never two at once,
 *  and not while the page is hidden; once shown again it is called straight away. */
export function startPolling(fn: () => Promise<unknown>, everyMs: number, page: Page = browserPage): Poller {
  let stopped = false;
  let inFlight = false;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const schedule = () => {
    if (stopped) return;
    clearTimeout(timer);
    timer = setTimeout(tick, everyMs);
  };
  const tick = async () => {
    if (stopped || inFlight) return;
    if (page.hidden()) return; // picked up again by `onShown`
    inFlight = true;
    try {
      await fn();
    } catch {
      /* the next call tries again */
    } finally {
      inFlight = false;
      schedule();
    }
  };
  const unlisten = page.onShown(() => {
    if (!stopped && !inFlight) {
      clearTimeout(timer);
      void tick();
    }
  });
  schedule();
  return {
    stop: () => {
      stopped = true;
      clearTimeout(timer);
      unlisten();
    },
  };
}

/** `startPolling` for a component: runs while `active`, and always calls the latest `fn`. */
export function usePoll(fn: () => Promise<unknown>, everyMs: number, active: boolean): void {
  const latest = useRef(fn);
  latest.current = fn;
  useEffect(() => {
    if (!active) return;
    const poller = startPolling(() => latest.current(), everyMs);
    return () => poller.stop();
  }, [active, everyMs]);
}

import Link from "next/link";
import type { ReactNode } from "react";
import { agentIsStale, STALE_AGENT } from "../devVersion";
import { hostedMode } from "../server/env";
import { agent } from "../server/agent";
import { cachedCodeVersion } from "../server/codeVersion";
import type { NavCounts } from "../types";
import { AppNav } from "./AppNav";
import { Logo, LogoMark } from "./Logo";
import { ThemeToggle } from "./ThemeToggle";

/** Sidebar on desktop, top bar under 1024 px (A11Y-02). In demo mode the badge is always visible (DEMO-04).
 *
 *  The top bar is one row — mark, badge, sections — about 56px. It was two (the wordmark and theme
 *  switch above the sections), ~108px pinned over a ~667px phone screen. The theme switch lives in
 *  Settings below 1024 px. */
export async function AppShell({ children }: { children: ReactNode }) {
  let counts: NavCounts | null = null;
  const dev = process.env.NODE_ENV === "development";
  // SET-08 (23 Nov): in development, which source the agent started with, beside the counts.
  const [navResult, health] = await Promise.allSettled([agent.navCounts(), dev ? agent.health() : Promise.resolve(null)]);
  if (navResult.status === "fulfilled") counts = navResult.value;
  // Otherwise the agent isn't reachable; pages explain it, the shell still renders.
  const stale =
    dev &&
    health.status === "fulfilled" &&
    agentIsStale({ dev, web: cachedCodeVersion(), agent: health.value?.codeVersion, reachable: counts !== null });
  const nav = counts ?? { jobs: 0, review: 0, demoMode: false };
  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[240px_1fr]">
      <a href="#main" className="sr-only z-50 rounded-control bg-accent-strong px-4 py-2 text-white focus:not-sr-only focus:fixed focus:top-3 focus:left-3">
        Skip to content
      </a>

      <aside className="hidden border-r border-line bg-surface lg:block">
        <div className="sticky top-0 flex h-dvh flex-col px-5 py-8">
          <Link href="/jobs" className="mb-8 rounded-control px-1" aria-label="WERA home">
            <Logo />
          </Link>
          <AppNav counts={nav} layout="sidebar" />
          <div className="mt-auto space-y-3 px-1">
            {nav.demoMode ? <DemoBadge /> : null}
            <ThemeToggle />
            {hostedMode() ? (
              <form action="/auth/signout" method="post">
                <button type="submit" className="min-h-11 text-small font-semibold text-ink-2 underline underline-offset-2 hover:text-forest-900">
                  Sign out
                </button>
              </form>
            ) : null}
            <p className="text-small text-ink-2">Self-hosted · v0.1</p>
          </div>
        </div>
      </aside>

      <header className="sticky top-0 z-20 flex items-center gap-3 border-b border-line bg-surface/95 px-4 pt-[max(0.375rem,env(safe-area-inset-top))] pb-1.5 backdrop-blur lg:hidden">
        <Link href="/jobs" className="flex min-h-11 shrink-0 items-center" aria-label="WERA home">
          <LogoMark className="size-8" />
        </Link>
        {nav.demoMode ? <DemoBadge /> : null}
        <AppNav counts={nav} layout="bar" />
      </header>

      <main id="main" className="min-w-0 px-4 pt-8 pb-24 sm:px-10 lg:px-16 lg:pt-14">
        {counts ? null : <AgentDown />}
        {stale ? <StaleAgent /> : null}
        {children}
      </main>
    </div>
  );
}

function DemoBadge() {
  return (
    <span
      className="inline-flex shrink-0 items-center rounded-none bg-amber-50 px-2.5 py-1 text-small font-semibold text-amber-700"
      title="Sample jobs and a mock model. No keys needed, nothing is spent."
    >
      Demo mode
    </span>
  );
}

/** SET-08: the agent started before the code the app is showing. A restart is the only fix. */
function StaleAgent() {
  const [before, after] = STALE_AGENT.split("`pnpm dev`");
  return (
    <p role="status" className="mb-6 rounded-none border border-amber-100 bg-amber-50 px-4 py-2 text-small text-amber-700">
      {before}
      <code className="font-mono">pnpm dev</code>
      {after}
    </p>
  );
}

function AgentDown() {
  return (
    <p role="alert" className="mb-6 rounded-none border border-amber-100 bg-amber-50 px-4 py-3 text-[15px] text-amber-700">
      Can&apos;t reach the WERA agent service. Start WERA with <code className="font-mono text-[14px]">pnpm dev</code>, which runs the web app and the agent together.
    </p>
  );
}

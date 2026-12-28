import { LogOut } from "lucide-react";
import Link from "next/link";
import { Suspense, type ReactNode } from "react";
import { hostedMode } from "../server/env";
import { AnalyticsIdentitySlot } from "./AnalyticsIdentitySlot";
import { AppNav } from "./AppNav";
import { FeedbackButton } from "./FeedbackButton";
import { Logo, LogoMark } from "./Logo";
import { DemoBadgeSlot, loadShellStatus, NavWithCounts, NO_COUNTS, ShellNotices } from "./ShellStatus";
import { ThemeToggle } from "./ThemeToggle";

/** Sidebar on desktop, top bar under 1024 px (A11Y-02). In demo mode the badge is always visible (DEMO-04).
 *
 *  The top bar is one row — mark, badge, sections — about 56px. It was two (the wordmark and theme
 *  switch above the sections), ~108px pinned over a ~667px phone screen. The theme switch lives in
 *  Settings below 1024 px.
 *
 *  4 Dec (M4): not async any more. The badges, demo badge and agent banners stream in their own
 *  `<Suspense>` slots (ShellStatus.tsx), from one promise started here, so the shell and the page's
 *  skeleton no longer wait on `/nav`. */
export function AppShell({ children }: { children: ReactNode }) {
  const status = loadShellStatus();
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
          <Suspense fallback={<AppNav counts={NO_COUNTS} layout="sidebar" />}>
            <NavWithCounts status={status} layout="sidebar" />
          </Suspense>
          <div className="mt-auto space-y-3 px-1">
            <Suspense fallback={null}>
              <DemoBadgeSlot status={status} />
            </Suspense>
            {/* 15 Dec (M46): feedback to the WERA team (the admin page lists it). */}
            <FeedbackButton />
            <ThemeToggle />
            {hostedMode() ? (
              <form action="/auth/signout" method="post">
                <button type="submit" className="min-h-11 text-small font-semibold text-ink-2 underline underline-offset-2 hover:text-forest-900">
                  Sign out
                </button>
              </form>
            ) : null}
            {/* 19 Dec: the hosted site is the beta; "Self-hosted" only on a local install. */}
            <p className="text-small text-ink-2">{hostedMode() ? "Beta" : "Self-hosted"} · v0.1</p>
          </div>
        </div>
      </aside>

      <header className="sticky top-0 z-20 flex items-center gap-3 border-b border-line bg-surface/95 px-4 pt-[max(0.375rem,env(safe-area-inset-top))] pb-1.5 backdrop-blur lg:hidden">
        <Link href="/jobs" className="flex min-h-11 shrink-0 items-center" aria-label="WERA home">
          <LogoMark className="size-8" />
        </Link>
        <Suspense fallback={null}>
          <DemoBadgeSlot status={status} />
        </Suspense>
        <Suspense fallback={<AppNav counts={NO_COUNTS} layout="bar" />}>
          <NavWithCounts status={status} layout="bar" />
        </Suspense>
        {/* 15 Dec (M46): feedback, as an icon; `ml-1` clears the nav's bleed as Sign out's does. */}
        <div className="ml-1 shrink-0">
          <FeedbackButton compact />
        </div>
        {/* Sign out on phones too (3 Dec): the sidebar's link is hidden below 1024 px, so there was
            no way out on a narrow screen. Last in the row; `ml-1` clears the nav's bleed (-mr-4). */}
        {hostedMode() ? (
          <form action="/auth/signout" method="post" className="ml-1 shrink-0">
            <button
              type="submit"
              aria-label="Sign out"
              title="Sign out"
              className="flex size-11 items-center justify-center rounded-control text-ink-2 hover:text-forest-900"
            >
              <LogOut className="size-5" aria-hidden="true" />
            </button>
          </form>
        ) : null}
      </header>

      <main id="main" className="min-w-0 px-4 pt-8 pb-24 sm:px-10 lg:px-16 lg:pt-14">
        <Suspense fallback={null}>
          <ShellNotices status={status} />
        </Suspense>
        <Suspense fallback={null}>
          <AnalyticsIdentitySlot />
        </Suspense>
        {children}
      </main>
    </div>
  );
}

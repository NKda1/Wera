import { agentIsStale, STALE_AGENT } from "../devVersion";
import { agent } from "../server/agent";
import { cachedCodeVersion } from "../server/codeVersion";
import type { NavCounts } from "../types";
import { AppNav } from "./AppNav";

// 4 Dec (M4): what the shell learns from the agent — the nav badges, demo mode, and in development
// whether the agent is stale — read once per request and streamed. AppShell used to await it before
// rendering anything, and a layout that waits on uncached data blocks navigation outright: no page,
// and not even the route's `loading.tsx`, until `/nav` answered. Now the frame and the skeleton
// paint at once and these slots fill in behind their `<Suspense>`.

export type ShellStatus = { counts: NavCounts | null; stale: boolean };

export const NO_COUNTS: NavCounts = { jobs: 0, review: 0, demoMode: false };

/** Never rejects: an unreachable agent is `counts: null`, which the pages explain (AgentDown). */
export async function loadShellStatus(): Promise<ShellStatus> {
  const dev = process.env.NODE_ENV === "development";
  // SET-08 (23 Nov): in development, which source the agent started with, beside the counts.
  const [navResult, health] = await Promise.allSettled([agent.navCounts(), dev ? agent.health() : Promise.resolve(null)]);
  const counts = navResult.status === "fulfilled" ? navResult.value : null;
  const stale =
    dev &&
    health.status === "fulfilled" &&
    agentIsStale({ dev, web: cachedCodeVersion(), agent: health.value?.codeVersion, reachable: counts !== null });
  return { counts, stale };
}

/** The nav with its badges. Its fallback is the same nav with none, so nothing moves when they land. */
export async function NavWithCounts({ status, layout }: { status: Promise<ShellStatus>; layout: "sidebar" | "bar" }) {
  const { counts } = await status;
  return <AppNav counts={counts ?? NO_COUNTS} layout={layout} />;
}

export async function DemoBadgeSlot({ status }: { status: Promise<ShellStatus> }) {
  const { counts } = await status;
  return counts?.demoMode ? <DemoBadge /> : null;
}

/** The banners over the page: the agent can't be reached, or (development) it runs older code. */
export async function ShellNotices({ status }: { status: Promise<ShellStatus> }) {
  const { counts, stale } = await status;
  return (
    <>
      {counts ? null : <AgentDown />}
      {stale ? <StaleAgent /> : null}
    </>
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

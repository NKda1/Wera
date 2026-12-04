// 3 Dec: the Upskills AI summary's logic, kept out of the components so it runs in plain Node
// tests (no DOM here) and so the switch can use it without pulling the lazy panel into the page's
// first bundle.

import type { UpskillsAiSummary, UpskillsAiSummaryState, UpskillsReport, UpskillsWin } from "@/lib/types";

const message = (err: unknown, fallback: string) => (err instanceof Error && err.message ? err.message : fallback);

/** A new CV with nothing searched yet: the agent counts only jobs scored since the last CV import,
 *  so a report with no jobs and no rows means there is nothing for this CV to show. A kind of role
 *  with no jobs while another has some is a filter, not an unsearched CV. */
export function notSearchedYet(
  report: Pick<UpskillsReport, "jobsConsidered" | "missing" | "quickWins" | "demand" | "withNearMisses" | "families">,
): boolean {
  return (
    report.jobsConsidered === 0 &&
    !report.missing.length &&
    !report.quickWins.length &&
    !report.demand.length &&
    !report.withNearMisses?.nearMisses &&
    !report.families.some((f) => f.jobs + f.nearMisses > 0)
  );
}

/** The switch: shown at once, saved through the settings PUT, put back (with a toast) if that fails. */
export async function saveSummaryAuto(
  next: boolean,
  deps: {
    set: (on: boolean) => void;
    save: (patch: { upskillsSummaryAuto: boolean }) => Promise<{ upskillsSummaryAuto: boolean }>;
    toast: (t: { tone: "error"; message: string }) => void;
  },
): Promise<boolean> {
  deps.set(next);
  try {
    const saved = await deps.save({ upskillsSummaryAuto: next });
    deps.set(saved.upskillsSummaryAuto ?? next);
    return true;
  } catch (err) {
    deps.set(!next);
    deps.toast({ tone: "error", message: message(err, "Couldn't save the AI summary setting.") });
    return false;
  }
}

export type SummaryView =
  | { kind: "loading" }
  | { kind: "writing"; previous?: UpskillsAiSummary }
  | { kind: "ready"; summary: UpskillsAiSummary }
  | { kind: "error"; message: string; previous?: UpskillsAiSummary };

export type SummaryDeps = {
  get: () => Promise<UpskillsAiSummaryState>;
  // `force` (3 Dec): Refresh and Retry ask the agent to write a new one, not hand back the kept one.
  post: (force?: boolean) => Promise<UpskillsAiSummary>;
};

/** One write per report version per page session. Held outside the component, so a remount (a new
 *  window or kind of role remounts the board) shares the write already made — or in flight —
 *  rather than paying for another. Only Refresh and Retry, the person's own clicks, write again. */
const writes = new Map<string, Promise<UpskillsAiSummary>>();

export function writeOnce(version: string, post: (force?: boolean) => Promise<UpskillsAiSummary>, force = false, cache = writes): Promise<UpskillsAiSummary> {
  let p = cache.get(version);
  if (!p || force) {
    p = post(force);
    cache.set(version, p);
  }
  return p;
}

/** On mount and on each new version: the kept summary if it's current, else one written now. */
export async function loadSummary(version: string, deps: SummaryDeps, show: (v: SummaryView) => void, cache = writes): Promise<void> {
  show({ kind: "loading" });
  let state: UpskillsAiSummaryState;
  try {
    state = await deps.get();
  } catch (err) {
    show({ kind: "error", message: message(err, "Couldn't load your summary.") });
    return;
  }
  if (state.summary && !state.stale) {
    show({ kind: "ready", summary: state.summary });
    return;
  }
  await write(version, deps, show, state.summary, false, cache);
}

/** Refresh, or Retry after an error: always writes, whatever this session wrote before. */
export function rewriteSummary(version: string, deps: SummaryDeps, show: (v: SummaryView) => void, previous?: UpskillsAiSummary, cache = writes) {
  return write(version, deps, show, previous, true, cache);
}

async function write(version: string, deps: SummaryDeps, show: (v: SummaryView) => void, previous: UpskillsAiSummary | undefined, force: boolean, cache: Map<string, Promise<UpskillsAiSummary>>) {
  show({ kind: "writing", previous });
  try {
    show({ kind: "ready", summary: await writeOnce(version, deps.post, force, cache) });
  } catch (err) {
    show({ kind: "error", message: message(err, "Couldn't write your summary."), previous });
  }
}

/** "+2.4 pts ATS": one decimal, always signed. */
export const pts = (n: number) => `+${(Math.round(n * 10) / 10).toFixed(1)}`;

export const winBadge = (status: UpskillsWin["status"]) => (status === "quick_win" ? "Quick win" : "New skill");

// ---- 4 Dec (M7): Luna recommends, and adds on request ----

/** "Add all quick wins": the summary's quick wins not added yet on this page. One already in the
 *  skills list is skipped by the save itself (`withSkill`), so this needn't read the CV. */
export const quickWinsToAdd = (summary: UpskillsAiSummary, added: Set<string>) =>
  summary.wins.filter((w) => w.status === "quick_win" && !added.has(w.term)).map((w) => w.term);

// 4 Dec (M11): the "I have this" steps moved to `lib/upskills` with the shared dialog
// (`lib/ui/HaveSkillDialog`), so the master CV's strength card asks the same way. Re-exported here
// for the page and its tests.
export { roleOptions, suggestLine, type HaveView, type LineDeps, type RoleOption } from "@/lib/upskills";

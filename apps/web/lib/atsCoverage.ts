// 3 Dec: how a pack's ATS coverage is shown, in one place for Review and the Tracker.

import type { AtsReport, Pack } from "./types";

export const NOT_MEASURED = "Not measured";
const NO_KEYWORDS = "Not measured: the post names no keywords.";

/** The coverage as the lists show it: a percentage, or "Not measured" when the report counted no
 *  keywords (the post named none) — its 0 is arithmetic, not a measurement, and read as "none of
 *  them" on every post WERA knew least about. `title` is the report's own reason. Null: no pack. */
export function coverageLabel(coverage: number | null | undefined, unmeasured?: string | null): { text: string; title?: string } | null {
  if (unmeasured) return { text: NOT_MEASURED, title: unmeasured };
  if (coverage == null) return null;
  return { text: `${Math.round(coverage * 100)}%` };
}

/** Why a report's coverage isn't a measurement — the keywords part's detail — or null when it is. */
export function unmeasuredReason(ats: Pick<AtsReport, "keywords" | "parts">): string | null {
  if (ats.keywords.length) return null;
  return ats.parts.find((p) => p.id === "keywords")?.detail ?? NO_KEYWORDS;
}

/** The master CV version a pack's report was measured against: the version it was re-checked
 *  against, or (reports from before 3 Dec) the one the pack was drafted for. */
export function measuredAgainst(pack: Pick<Pack, "cv" | "ats">): number {
  return pack.ats.cvVersion ?? pack.cv.cvVersion;
}

/** Whether "Re-check ATS" has something to do: the master CV has moved on since the report. */
export function canRecheck(pack: Pick<Pack, "cv" | "ats">, currentCvVersion: number): boolean {
  return currentCvVersion > measuredAgainst(pack);
}

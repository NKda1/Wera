import type { AtsCompare, CompareKeyword } from "@/lib/types";

/** What a highlighted word is: on the CV, in the master CV but not this pack, or in neither. */
export type Mark = CompareKeyword["status"];

export type Segment = { text: string; mark?: Mark; term?: string };

/**
 * ATSC-08: a page cut into plain runs and highlighted keywords, from the agent's spans.
 *
 * The spans are the agent's (`nodes.ats.term_spans`), found by the matcher the ATS card counts
 * with, so nothing here decides what matches — it only lays them out. Two keywords can claim the
 * same words ("Python" inside "Python development"): the earlier start wins, then the longer, as
 * resume-matcher's longest-first highlighter does, and an overlapping span is skipped rather than
 * nested.
 */
export function segments(text: string, keywords: CompareKeyword[], side: "job" | "cv"): Segment[] {
  const spans = keywords
    .flatMap((k) => (side === "job" ? k.jobSpans : k.cvSpans).map((s) => ({ ...s, mark: k.status, term: k.term })))
    .filter((s) => s.start >= 0 && s.end <= text.length && s.start < s.end)
    .sort((a, b) => a.start - b.start || b.end - a.end);
  const out: Segment[] = [];
  let at = 0;
  for (const s of spans) {
    if (s.start < at) continue;
    if (s.start > at) out.push({ text: text.slice(at, s.start) });
    out.push({ text: text.slice(s.start, s.end), mark: s.mark, term: s.term });
    at = s.end;
  }
  if (at < text.length) out.push({ text: text.slice(at) });
  return out;
}

/** resume-matcher's colour bands for a match percentage: 80 and up, 60 and up, below. */
export function matchBand(percent: number): "good" | "fair" | "poor" {
  return percent >= 80 ? "good" : percent >= 60 ? "fair" : "poor";
}

/**
 * 4 Dec (M10): a keyword as the panel names it. A grouped ask — "LLM platforms" for a post's
 * "platforms such as Anthropic, OpenAI, Google" — shows the post's alternatives, since any one
 * of them meets it.
 */
export function keywordLabel(k: Pick<CompareKeyword, "term" | "anyOf">): string {
  return k.anyOf?.length ? `${k.term} (any of: ${k.anyOf.join(", ")})` : k.term;
}

/**
 * 4 Dec (M10): which of the CV's words counts for a keyword when it isn't the keyword itself —
 * "on your CV via Claude" for "LLM platforms". Null for a missing keyword or one the CV names as
 * written. The agent decides it (`vocab.backed_by`); this only says it.
 */
export function backingNote(k: Pick<CompareKeyword, "status" | "backedBy">): string | null {
  return k.backedBy && k.status !== "missing" ? `on your CV via ${k.backedBy}` : null;
}

/** A highlight's tooltip: the keyword, its mark, and what backs it. */
export function markTitle(k: Pick<CompareKeyword, "term" | "anyOf" | "status" | "backedBy">, markLabel: string): string {
  const note = backingNote(k);
  return [keywordLabel(k), markLabel, ...(note ? [note] : [])].join(" · ");
}

/** The keywords the panel spells out under the key: grouped asks and ones backed by another word. */
export function explained(keywords: CompareKeyword[]): CompareKeyword[] {
  return keywords.filter((k) => k.anyOf?.length || backingNote(k));
}

/** The stats bar's numbers, all from the one response, so they agree with each other. */
export function compareStats(view: Pick<AtsCompare, "keywords" | "coverage" | "potentialCoverage">) {
  const count = (m: Mark) => view.keywords.filter((k) => k.status === m).length;
  return {
    total: view.keywords.length,
    matched: count("matched"),
    inCv: count("in_cv"),
    missing: count("missing"),
    percent: Math.round(view.coverage * 100),
    potential: Math.round(view.potentialCoverage * 100),
  };
}

/** How each keyword state is drawn, on the ad and the CV and in the legend (Phase 3, FinalReview): on your
 *  CV a solid green underline, in your master CV but not this pack a solid amber one, not in your CV a
 *  dotted red one. Colour is never the only signal: the line style and the legend's words carry it too. */
export const markStyle: Record<Mark, { label: string; className: string }> = {
  matched: { label: "On your CV", className: "bg-mint-100 text-forest-900 underline decoration-forest-700 decoration-2 underline-offset-2" },
  in_cv: { label: "In your master CV, not this pack", className: "bg-amber-50 text-amber-700 underline decoration-amber-500 decoration-dashed decoration-2 underline-offset-2" },
  missing: { label: "Not in your CV", className: "bg-red-50 text-red-700 underline decoration-red-700 decoration-dotted decoration-2 underline-offset-2" },
};

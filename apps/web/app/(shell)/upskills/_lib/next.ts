import type { NextMove, QuickWin } from "@/lib/types";

// The Upskills right column (Phase 3, FinalUpskills): "Learn next" is the heaviest gap, "Your easiest win"
// the top quick win. Both step past a skill the person has just added, so neither offers what's listed.

/** "Find a free course": a web search, as the user chose (19 Dec), not a course catalogue WERA would have
 *  to keep current. */
export function courseSearchUrl(term: string): string {
  return `https://www.google.com/search?q=${encodeURIComponent(`free ${term} course for beginners`)}`;
}

const has = (added: ReadonlySet<string>, term: string) => [...added].some((a) => a.toLowerCase() === term.toLowerCase());

/** The first next move (they come heaviest first) not just added. */
export function learnNext(moves: readonly NextMove[], added: ReadonlySet<string>): NextMove | null {
  return moves.find((m) => !has(added, m.term)) ?? null;
}

/** The first quick win not already on the skills list, nor just added. */
export function easiestWin(wins: readonly QuickWin[], added: ReadonlySet<string>): QuickWin | null {
  return wins.find((w) => !w.inSkills && !has(added, w.term)) ?? null;
}

import { scoreBand } from "@/lib/scoring";

// The line under "Today's shortlist" (19 Dec, beta): counted from the jobs on the list, not the channel
// totals, which only a board search updated (a Reed search left "0 board search" over four jobs).
// "Strong" is 6.5 or more, as the Master CV's strength card counts it (`strongAt`), not every job on the list.
const FROM: Record<string, string> = {
  board_search: "from the search",
  email_alert: "from alert emails",
  watchlist: "from employer feeds",
  manual: "you added",
};

type Counted = { fit: { total: number }; foundBy?: { channel: string } };

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

export function shortlistSummary(jobs: readonly Counted[]): string {
  if (!jobs.length) return "No jobs yet";
  const strong = jobs.filter((j) => scoreBand(j.fit.total) !== "weak").length;
  const by = new Map<string, number>();
  for (const j of jobs) {
    const label = j.foundBy && FROM[j.foundBy.channel];
    if (label) by.set(label, (by.get(label) ?? 0) + 1);
  }
  const places = [...by].sort((a, b) => b[1] - a[1]).map(([label, n]) => `${n} ${label}`);
  return [plural(jobs.length, "job", "jobs"), plural(strong, "strong match", "strong matches"), ...places].join(" · ");
}

import type { CvInsights } from "@/lib/types";
import { Skeleton } from "@/lib/ui/Skeleton";
import { cn } from "@/lib/ui/cn";
import { pct } from "../_lib/editor";

/** The header strip (CV-11): how ready the saved CV is for an ATS in general — the share of what the
 *  recent jobs ask that the skills list names, how its lines read, the summary and skills against
 *  ATSC-09's targets, and the packs' ATS scores. */
export function Readiness({ insights, failed }: { insights?: CvInsights | null; failed?: string }) {
  if (failed) return <p className="mt-5 text-small text-ink-2">How your CV performs isn&apos;t available right now: {failed}</p>;
  if (!insights) return <Skeleton className="mt-5 h-20 w-full" />;
  const r = insights.readiness;
  const tiles: { label: string; value: string; note: string; ok: boolean }[] = [
    {
      label: "Keywords listed",
      value: r.jobs ? pct(r.listedShare) : "–",
      note: r.jobs ? `of what ${r.jobs} recent job${r.jobs === 1 ? "" : "s"} ask; ${pct(r.shownShare)} shown anywhere on the CV` : "No scored jobs in the last 60 days",
      ok: !r.jobs || r.listedShare >= 0.6,
    },
    { label: "Action verbs", value: pct(r.actionShare), note: `of ${r.lines} line${r.lines === 1 ? "" : "s"} open with what you did`, ok: r.actionShare >= 0.8 },
    { label: "Figures", value: pct(r.numberShare), note: "of lines state a number", ok: r.numberShare >= 0.5 },
    { label: "Summary", value: `${r.summary.count}`, note: `words; aim for ${r.summary.low}–${r.summary.high}`, ok: r.summary.ok },
    { label: "Skills", value: `${r.skills.count}`, note: `packs list up to ${insights.skillsLimit}`, ok: r.skills.ok },
  ];
  if (r.atsAverage != null) {
    tiles.push({ label: "ATS average", value: `${Math.round(r.atsAverage)}`, note: `over ${r.packs} pack${r.packs === 1 ? "" : "s"}`, ok: r.atsAverage >= 75 });
  }
  return (
    <section aria-label="How your CV performs" className="mt-5">
      <dl className="grid grid-cols-2 gap-0.5 border-2 border-edge bg-edge sm:grid-cols-3 2xl:grid-cols-6">
        {tiles.map((t) => (
          <div key={t.label} className="bg-surface px-3.5 py-2.5">
            <dt className="text-small text-ink-2">{t.label}</dt>
            <dd>
              <span className={cn("text-[20px] font-bold tabular-nums", t.ok ? "text-forest-900" : "text-amber-700")}>{t.value}</span>
              <span className="ml-1.5 text-small text-ink-2">{t.note}</span>
            </dd>
          </div>
        ))}
      </dl>
      <p className="mt-1.5 text-small text-ink-2">As saved, version {insights.cvVersion}, against the jobs WERA scored in the last {r.windowDays} days.</p>
    </section>
  );
}

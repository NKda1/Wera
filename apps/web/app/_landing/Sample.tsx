import { buttonClass } from "@/lib/ui/Button";
import { DotShadow } from "@/lib/ui/DotShadow";
import { ScoreRing } from "@/lib/ui/ScoreRing";
import { SubScoreBar } from "@/lib/ui/SubScoreBar";

// The hero's right column (19 Dec, FinalLanding): a sample job card and a "New since 08:00" list, so the
// first screen shows the product rather than describes it. Labelled as a sample, and its buttons are
// pictures of buttons: nothing here acts.
const BARS: [string, number][] = [
  ["Core stack", 9],
  ["Adjacent", 8],
  ["Experience", 7],
  ["Eligibility", 9],
];

const NEW: [string, string, number][] = [
  ["Graduate Data Analyst · Harbour Bank", "4h", 7.9],
  ["Insights Assistant · Fernway Media", "5h", 7.6],
  ["CRM Executive · Oakline Travel", "7h", 7.1],
];

function AtsLine({ label, value }: { label: string; value: number }) {
  return (
    <div className="grid grid-cols-[72px_1fr_40px] items-center gap-3 text-small">
      <span className="text-ink-2">{label}</span>
      <span className="h-3 border-2 border-edge bg-surface bg-dots-soft" aria-hidden="true">
        <span className="block h-full bg-accent" style={{ width: `${value}%` }} />
      </span>
      <span className="text-right font-mono font-semibold">{value}%</span>
    </div>
  );
}

export function SampleJob() {
  return (
    <figure aria-label="Sample: what WERA shows you" className="m-0 flex min-w-0 flex-col gap-6">
      <DotShadow tone="dark" offset={16}>
        <article className="border-2 border-edge bg-surface p-5 text-ink shadow-hard-lg sm:p-6">
          <div className="flex items-start justify-between gap-4">
            <div className="min-w-0">
              <p className="flex flex-wrap gap-2 text-[12px] font-semibold">
                <span className="border-2 border-edge bg-accent px-2 py-0.5 text-white">NEW · 2h ago</span>
                <span className="border-2 border-edge bg-mint-100 px-2 py-0.5 text-forest-900">Direct from Greenhouse</span>
              </p>
              <h2 className="mt-3 text-[22px] leading-tight font-bold tracking-[-0.01em]">Junior Marketing Analyst</h2>
              <p className="mt-1 text-small text-ink-2">Northwind Retail · London · Hybrid</p>
            </div>
            <div className="flex shrink-0 flex-col items-center gap-1.5">
              <ScoreRing score={8.4} size="sm" />
              <span className="bg-surface text-[12px] text-ink-2">fit · #1</span>
            </div>
          </div>
          <div className="mt-5 flex flex-col gap-1.5">
            {BARS.map(([label, score]) => (
              <SubScoreBar key={label} label={label} score={score} />
            ))}
          </div>
          <div className="mt-5 flex flex-col gap-1.5 border-t-2 border-line pt-4">
            <p className="text-small font-semibold">Applicant-tracking match</p>
            <AtsLine label="Your CV" value={41} />
            <AtsLine label="Tailored" value={86} />
          </div>
          <div className="mt-5 flex gap-3" aria-hidden="true">
            <span className={buttonClass("primary", "flex-1")}>Approve</span>
            <span className={buttonClass("secondary", "flex-1")}>Snooze</span>
          </div>
        </article>
      </DotShadow>
      <div className="border-2 border-edge bg-surface p-4 text-ink shadow-hard">
        <p className="text-small font-semibold">New since 08:00 · 3 more</p>
        <ul className="mt-2 flex flex-col gap-2">
          {NEW.map(([title, age, score]) => (
            <li key={title} className="flex items-center gap-3 text-small">
              <span className="min-w-0 flex-1 truncate">{title}</span>
              <span className="text-ink-2">{age}</span>
              <span className="border-2 border-edge px-1.5 font-mono font-semibold">{score.toFixed(1)}</span>
            </li>
          ))}
        </ul>
      </div>
      <figcaption className="text-small text-[#a9bfb1]">Sample jobs and scores, for illustration</figcaption>
    </figure>
  );
}

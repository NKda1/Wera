import type { ReactNode } from "react";

// "Four things a job board can't do for you" (19 Dec, FinalLanding): CV fit, Upskills, speed, every
// degree, the order of the 17 Dec positioning. Each card carries a small picture of the thing itself.
function Feature({ n, title, body, children }: { n: string; title: string; body: string; children: ReactNode }) {
  return (
    <li className="relative flex min-w-0 flex-col gap-3 border-2 border-edge bg-surface p-6 shadow-hard-lg">
      {/* A dotted corner, fading out: decoration only. */}
      <div aria-hidden="true" className="pointer-events-none absolute top-0 right-0 size-24 bg-dots [mask-image:linear-gradient(to_bottom_left,#000,transparent_70%)]" />
      <p className="relative self-start border-2 border-edge bg-accent px-2 py-0.5 font-mono text-[13px] font-bold text-white shadow-hard-sm">{n}</p>
      <h3 className="relative text-[21px] leading-tight font-bold tracking-[-0.01em]">{title}</h3>
      <p className="relative text-[15px] text-ink-2">{body}</p>
      <div className="relative mt-auto pt-2">{children}</div>
    </li>
  );
}

const ASKS: [string, number, boolean][] = [
  ["Excel", 72, true],
  ["SQL", 58, false],
  ["Power BI", 41, true],
  ["Python", 33, false],
];

const FIELDS = ["Accounting", "Law", "Civil engineering", "Nursing", "Marketing", "Software", "Public policy", "Construction", "+ 22 more"];

export function Features() {
  return (
    <ol className="grid gap-8 md:grid-cols-2">
      <Feature
        n="01"
        title="Your experience, in the employer's language"
        body="WERA works out which roles you genuinely fit, then rewrites your CV for each: most relevant experience first, in that ad's own words."
      >
        <div className="grid gap-3 text-small">
          <div className="border-2 border-edge bg-mint-50 p-3">
            <p className="font-semibold text-ink-2">Your CV says</p>
            <p className="mt-1">Business Strategy module: group project (5 people). I led it; we sized the market in Excel and wrote the report (72%).</p>
          </div>
          <div className="border-2 border-edge bg-mint-100 p-3 shadow-hard-sm-accent">
            <p className="font-semibold text-forest-900">Tailored for Marketing Analyst</p>
            <p className="mt-1">Led a 5-person team on market sizing in Excel; delivered the recommendation report (graded 72%).</p>
          </div>
        </div>
      </Feature>
      <Feature
        n="02"
        title="See what your market wants"
        body="Upskills reads the real ads in your field and ranks the skills employers ask for. Gaps costing you interviews are flagged first."
      >
        <div role="img" aria-label="Sample chart: Excel asked by 72% of ads, SQL 58%, Power BI 41%, Python 33%; SQL and Python are not on the CV." className="flex flex-col gap-2">
          {ASKS.map(([skill, share, onCv]) => (
            <div key={skill} className="grid grid-cols-[72px_1fr_40px] items-center gap-3 text-small">
              <span>{skill}</span>
              <span className="h-3.5 border-2 border-edge bg-surface bg-dots-soft">
                <span className={`block h-full ${onCv ? "bg-accent" : "bg-amber-500"}`} style={{ width: `${share}%` }} />
              </span>
              <span className="text-right font-mono">{share}%</span>
            </div>
          ))}
          <p className="mt-1 flex gap-4 text-[12px] text-ink-2">
            <span className="flex items-center gap-1.5">
              <span className="size-2.5 bg-accent" />
              On your CV
            </span>
            <span className="flex items-center gap-1.5">
              <span className="size-2.5 bg-amber-500" />
              Not on your CV
            </span>
          </p>
        </div>
      </Feature>
      <Feature
        n="03"
        title="Apply before the queue forms"
        body="Jobs come straight from employers' own hiring systems, often hours old. Approve a batch and every CV and cover letter is written at once."
      >
        <ol className="flex flex-col gap-2 border-l-2 border-edge pl-4 text-small">
          {[
            ["09:12", "Posted on the employer's careers site"],
            ["09:20", "WERA finds it and scores it against your CV"],
            ["09:45", "You apply with a tailored CV and letter"],
            ["Days later", "Aggregator sites list it"],
          ].map(([time, what], i) => (
            <li key={time} className={i === 3 ? "text-ink-2" : undefined}>
              <span className="mr-2 font-mono font-semibold">{time}</span>
              {what}
            </li>
          ))}
        </ol>
      </Feature>
      <Feature n="04" title="Whatever you studied" body="30 industries across the UK, Europe and North America. Ads in other languages are translated for you.">
        <ul aria-label="Some of the fields WERA covers" className="flex flex-wrap gap-2">
          {FIELDS.map((f) => (
            <li key={f} className="border-2 border-edge bg-mint-100 px-2.5 py-0.5 text-small">
              {f}
            </li>
          ))}
        </ul>
      </Feature>
    </ol>
  );
}

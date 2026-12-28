"use client";

import { ExternalLink } from "lucide-react";

import type { NextMove, QuickWin } from "@/lib/types";
import { Button, buttonClass } from "@/lib/ui/Button";
import { cardClass } from "@/lib/ui/Card";

import { courseSearchUrl, easiestWin, learnNext } from "../_lib/next";
import type { SkillAdder } from "./useAddSkill";

// The right column (Phase 3, FinalUpskills): "Learn next", the heaviest gap, on a dark card, and "Your
// easiest win", the top quick win. Both add through the ordinary skills save (`useAddSkill`), which asks
// first, and step past a skill once it's added. Nothing shows when there is nothing to offer.
export function NextColumn({
  moves,
  wins,
  jobs,
  adder,
}: {
  moves: NextMove[];
  wins: QuickWin[];
  jobs: number;
  adder: SkillAdder;
}) {
  const { added, busy, request } = adder;
  const next = learnNext(moves, added);
  const win = easiestWin(wins, added);
  if (!next && !win) return null;
  return (
    <aside aria-label="What to do next" className="flex min-w-0 flex-col gap-7">
      {next ? (
        <section aria-labelledby="learn-next-title" className="relative overflow-hidden border-2 border-edge bg-night p-6 text-night-muted shadow-hard-lg-accent">
          {/* The dots sit in the bottom-right corner, behind the solid buttons, never behind text (review fix). */}
          <div aria-hidden="true" className="pointer-events-none absolute right-0 bottom-0 h-28 w-40 bg-dots-dark [mask-image:linear-gradient(to_top_left,#000,transparent_75%)]" />
          <p className="relative font-mono text-[12px] tracking-[0.06em] text-night-accent uppercase">Learn next</p>
          <h2 id="learn-next-title" className="relative mt-2 text-[34px] leading-tight font-bold tracking-[-0.02em] text-night-ink [overflow-wrap:anywhere]">
            {next.term}
          </h2>
          <p className="relative mt-2 text-[15px] leading-relaxed">
            Asked by {next.jobs} of {jobs} {jobs === 1 ? "job" : "jobs"}. Of what your CV doesn&apos;t show, it weighs most on these jobs.
          </p>
          <div className="relative mt-4 flex flex-col gap-3">
            <a href={courseSearchUrl(next.term)} target="_blank" rel="noopener noreferrer" className={buttonClass("primary")}>
              Find a free course
              <ExternalLink className="size-4" aria-hidden="true" />
              <span className="sr-only">(opens a web search in a new tab)</span>
            </a>
            <Button variant="secondary" className="py-2.5 text-center whitespace-normal! shadow-hard-accent! hover:shadow-hard-accent!" busy={busy === next.term} onClick={() => request([next.term])}>
              I already know {next.term}: add it to my skills
            </Button>
          </div>
        </section>
      ) : null}

      {win ? (
        <section aria-labelledby="easiest-win-title" className={cardClass("default", "flex flex-col gap-3 p-5")}>
          <h2 id="easiest-win-title" className="text-[17px] font-bold">
            Your easiest win
          </h2>
          <p className="flex flex-wrap items-center gap-2">
            <span className="text-[16px] font-bold [overflow-wrap:anywhere]">{win.term}</span>
            <span className="border-2 border-edge bg-mint-100 px-2 py-0.5 text-[12px] font-semibold text-forest-900">Quick win</span>
          </p>
          <p className="text-[14px] leading-relaxed text-ink-2">
            Your CV already shows it: &ldquo;{win.line.replace(/[.\s]+$/, "")}&rdquo;. List it in your skills and the {win.jobs} {win.jobs === 1 ? "job" : "jobs"} that ask for it can see it.
          </p>
          <Button variant="secondary" className="self-start" busy={busy === win.term} onClick={() => request([win.term])}>
            Add to skills
          </Button>
        </section>
      ) : null}

    </aside>
  );
}

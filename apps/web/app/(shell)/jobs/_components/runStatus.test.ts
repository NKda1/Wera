import { describe, expect, it } from "vitest";
import type { IntakeRun } from "@/lib/types";
import { runStatus } from "./SearchRun";

// 31 Nov: a finished run's line says what the provider guards refused it, after its counts.
function run(over: Partial<IntakeRun>): IntakeRun {
  return {
    id: "r1",
    channel: "board_search",
    status: "succeeded",
    progress: 1,
    phase: "done",
    detail: null,
    done: 0,
    total: 0,
    queries: 0,
    results: 0,
    newJobs: 0,
    creditsUsed: 0,
    creditsSaved: 0,
    localPages: 0,
    fallbackPages: 0,
    queued: 0,
    batchSize: 0,
    errors: [],
    refusals: [],
    stageProgress: 0,
    log: [],
    ...over,
  } as unknown as IntakeRun;
}

describe("the run line", () => {
  it("says nothing extra when no provider refused the run", () => {
    expect(runStatus(run({ newJobs: 3 }))).toBe("Done · 3 new jobs · 0 credits");
  });

  it("says why a provider was refused, after the counts", () => {
    const line = runStatus(
      run({
        newJobs: 2,
        refusals: ["serper: your share of the day is used (12 searches not sent)"],
      }),
    );
    expect(line).toBe(
      "Done · 2 new jobs · 0 credits · serper: your share of the day is used (12 searches not sent)",
    );
  });

  it("keeps the reason on a run that found nothing, so it doesn't read as a search that found nothing", () => {
    expect(runStatus(run({ channel: "watchlist", refusals: ["adzuna: today's daily budget is spent (1 search not sent)"] }))).toBe(
      "Done · nothing new · adzuna: today's daily budget is spent (1 search not sent)",
    );
  });
});

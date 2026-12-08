import { describe, expect, it } from "vitest";
import { POLL_CAP_MS, rescoreStatus, shouldPoll } from "./StrengthCard";

// 6 Dec (M22): the card after a CV save, while the jobs are re-scored against it.
describe("re-scoring after a save", () => {
  it("polls while a re-score runs, for ten minutes at most", () => {
    expect(shouldPoll({ rescoring: true }, 0, 5_000)).toBe(true);
    expect(shouldPoll({ rescoring: true }, 0, POLL_CAP_MS)).toBe(false);
    expect(shouldPoll({ rescoring: false }, 0, 5_000)).toBe(false);
  });

  it("says how many jobs are left and whose numbers these are", () => {
    expect(rescoreStatus({ rescoring: true, staleJobs: 12, fromPrevious: false })).toBe("Re-scoring 12 jobs against your new CV…");
    expect(rescoreStatus({ rescoring: true, staleJobs: 30, fromPrevious: true })).toBe("From your previous CV — re-scoring 30 jobs against your new CV…");
    expect(rescoreStatus({ rescoring: false, staleJobs: 1, fromPrevious: false })).toBe("1 job still scored against an older CV waits to be re-scored");
    expect(rescoreStatus({ rescoring: false, staleJobs: 0, fromPrevious: false })).toBeNull();
  });
});

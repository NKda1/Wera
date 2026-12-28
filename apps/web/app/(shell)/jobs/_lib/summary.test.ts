import { describe, expect, it } from "vitest";

import { shortlistSummary } from "./summary";

const job = (total: number, channel?: string) => ({ fit: { total }, foundBy: channel ? { channel, at: "2026-12-19T21:00:00Z" } : undefined });

describe("the shortlist's summary line (19 Dec)", () => {
  it("counts the jobs on the list, where they came from, and only 6.5+ as strong", () => {
    // A Reed search left 4 jobs while the channel totals said "0 board search" and "4 strong" counted all four.
    expect(shortlistSummary([job(8), job(5.5), job(7, "board_search"), job(8.4, "board_search")])).toBe(
      "4 jobs · 3 strong matches · 2 from the search",
    );
  });

  it("says so when the list is empty", () => {
    expect(shortlistSummary([])).toBe("No jobs yet");
  });

  it("names each place once, in order of size", () => {
    expect(shortlistSummary([job(9, "email_alert"), job(6, "board_search"), job(6, "board_search")])).toBe(
      "3 jobs · 1 strong match · 2 from the search · 1 from alert emails",
    );
  });
});

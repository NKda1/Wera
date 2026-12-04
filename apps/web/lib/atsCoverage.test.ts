import { describe, expect, it } from "vitest";
import { canRecheck, coverageLabel, measuredAgainst, NOT_MEASURED, unmeasuredReason } from "./atsCoverage";
import type { AtsPart, Pack } from "./types";

const part = (over: Partial<AtsPart> = {}): AtsPart => ({ id: "keywords", label: "Keywords", points: null, max: 0, detail: "Not measured: the post names no keywords.", ...over });
const pack = (cv: number, ats?: number) => ({ cv: { cvVersion: cv }, ats: { cvVersion: ats } }) as unknown as Pick<Pack, "cv" | "ats">;

describe("coverageLabel", () => {
  it("is a percentage when the report counted keywords", () => {
    expect(coverageLabel(0.4)).toEqual({ text: "40%" });
    expect(coverageLabel(0)).toEqual({ text: "0%" });
  });

  it("says Not measured, with the reason as its title, when the post named no keywords", () => {
    expect(coverageLabel(0, "Not measured: the post names no keywords.")).toEqual({ text: NOT_MEASURED, title: "Not measured: the post names no keywords." });
  });

  it("is nothing when there's no pack", () => {
    expect(coverageLabel(undefined)).toBeNull();
    expect(coverageLabel(null, null)).toBeNull();
  });
});

describe("unmeasuredReason", () => {
  it("is the keywords part's detail for a report with no keywords", () => {
    expect(unmeasuredReason({ keywords: [], parts: [part({ detail: "Not measured: none." })] })).toBe("Not measured: none.");
  });

  it("falls back to a plain reason for a report from before the parts", () => {
    expect(unmeasuredReason({ keywords: [], parts: [] })).toBe("Not measured: the post names no keywords.");
  });

  it("is null once there is something to count, even at 0%", () => {
    expect(unmeasuredReason({ keywords: [{ term: "Xero", weight: "required", matched: false, inMasterCv: false, anyOf: [] }], parts: [part()] })).toBeNull();
  });
});

describe("re-checking against the current CV", () => {
  it("measures a report from before 3 Dec against the version the pack was drafted for", () => {
    expect(measuredAgainst(pack(10))).toBe(10);
    expect(measuredAgainst(pack(10, 13))).toBe(13);
  });

  it("is offered while the master CV is ahead of the report", () => {
    expect(canRecheck(pack(10), 13)).toBe(true);
    expect(canRecheck(pack(10, 13), 13)).toBe(false);
    expect(canRecheck(pack(13), 13)).toBe(false);
  });
});

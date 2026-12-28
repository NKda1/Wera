import { describe, expect, it } from "vitest";
import type { CompareKeyword } from "@/lib/types";
import { backingNote, compareStats, explained, keywordLabel, markTitle, matchBand, segments } from "./highlight";

const kw = (term: string, status: CompareKeyword["status"], jobSpans: [number, number][], cvSpans: [number, number][] = []): CompareKeyword => ({
  term,
  status,
  weight: "required",
  anyOf: [],
  jobSpans: jobSpans.map(([start, end]) => ({ start, end })),
  cvSpans: cvSpans.map(([start, end]) => ({ start, end })),
});

describe("segments", () => {
  const text = "Python development and SQL, plus C#.";

  it("cuts the page into plain runs and marked keywords, in order", () => {
    const out = segments(text, [kw("SQL", "matched", [[23, 26]]), kw("C#", "missing", [[33, 35]])], "job");
    expect(out.map((s) => s.text).join("")).toBe(text);
    expect(out.filter((s) => s.mark).map((s) => [s.text, s.mark])).toEqual([
      ["SQL", "matched"],
      ["C#", "missing"],
    ]);
  });

  it("gives overlapping keywords to the earlier, then the longer, and never nests them", () => {
    const out = segments(text, [kw("Python", "matched", [[0, 6]]), kw("Python development", "in_cv", [[0, 18]])], "job");
    expect(out[0]).toEqual({ text: "Python development", mark: "in_cv", term: "Python development" });
    expect(out.map((s) => s.text).join("")).toBe(text);
  });

  it("reads the side asked for, and ignores spans outside the text", () => {
    const k = kw("SQL", "matched", [[23, 26]], [[0, 3], [90, 99]]);
    expect(segments("SQL only", [k], "cv")).toEqual([{ text: "SQL", mark: "matched", term: "SQL" }, { text: " only" }]);
  });

  it("returns the page whole when nothing matches", () => {
    expect(segments(text, [], "cv")).toEqual([{ text }]);
  });
});

describe("matchBand", () => {
  it("uses resume-matcher's 80 and 60", () => {
    expect([matchBand(80), matchBand(79), matchBand(60), matchBand(59)]).toEqual(["good", "fair", "fair", "poor"]);
  });
});

describe("compareStats", () => {
  it("counts each status and rounds the weighted coverage", () => {
    const view = { keywords: [kw("A", "matched", []), kw("B", "in_cv", []), kw("C", "missing", []), kw("D", "missing", [])], coverage: 0.333, potentialCoverage: 0.5 };
    expect(compareStats(view)).toEqual({ total: 4, matched: 1, inCv: 1, missing: 2, percent: 33, potential: 50 });
  });

  it("counts a grouped ask once, however many alternatives it lists", () => {
    const grouped = { ...kw("LLM platforms", "in_cv", []), anyOf: ["Anthropic", "OpenAI", "Google"], backedBy: "Claude" };
    const view = { keywords: [grouped, kw("RAG", "matched", [])], coverage: 0.5, potentialCoverage: 1 };
    expect(compareStats(view)).toMatchObject({ total: 2, matched: 1, inCv: 1, missing: 0 });
  });
});

// 4 Dec (M10): the screenshot's post listed seven vendors as seven gaps; one ask now, met by any.
describe("grouped and backed keywords", () => {
  const grouped = { ...kw("LLM platforms", "in_cv", []), anyOf: ["Anthropic", "OpenAI"], backedBy: "Claude" };

  it("names a grouped ask with its alternatives", () => {
    expect(keywordLabel(grouped)).toBe("LLM platforms (any of: Anthropic, OpenAI)");
    expect(keywordLabel(kw("RAG", "matched", []))).toBe("RAG");
  });

  it("says which CV word backs it, unless it is missing or backed as written", () => {
    expect(backingNote(grouped)).toBe("on your CV via Claude");
    expect(backingNote({ ...grouped, status: "matched", backedBy: "Anthropic" })).toBe("on your CV via Anthropic");
    expect(backingNote({ ...grouped, status: "missing" })).toBeNull();
    expect(backingNote(kw("RAG", "matched", []))).toBeNull();
  });

  it("puts both in a highlight's tooltip", () => {
    expect(markTitle(grouped, "In your master CV, not this pack")).toBe(
      "LLM platforms (any of: Anthropic, OpenAI) · In your master CV, not this pack · on your CV via Claude",
    );
    expect(markTitle(kw("RAG", "matched", []), "On your CV")).toBe("RAG · On your CV");
  });

  it("spells out only the grouped and the backed-by-another-word keywords", () => {
    const plain = kw("RAG", "matched", []);
    const salesforce = kw("Salesforce", "missing", []);
    expect(explained([plain, grouped, salesforce]).map((k) => k.term)).toEqual(["LLM platforms"]);
  });
});

describe("markStyle (Phase 3, FinalReview)", () => {
  it("draws the three keyword states apart by line as well as colour: solid green, dashed amber, dotted red", async () => {
    const { markStyle } = await import("./highlight");
    expect(markStyle.matched.className).toMatch(/decoration-forest-700/);
    expect(markStyle.in_cv.className).toMatch(/decoration-amber-500/);
    expect(markStyle.missing.className).toMatch(/decoration-dotted/);
    expect(markStyle.matched.className).not.toMatch(/decoration-(dotted|dashed)/);
    // Phase 3 minor M1 (20 Dec): solid amber differed from solid green by colour alone.
    expect(markStyle.in_cv.className).toMatch(/decoration-dashed/);
    expect(markStyle.in_cv.label).toBe("In your master CV, not this pack");
  });
});

import { describe, expect, it } from "vitest";

import type { NextMove, QuickWin } from "@/lib/types";

import { courseSearchUrl, easiestWin, learnNext } from "./next";

const move = (term: string): NextMove => ({ term, askedBy: [], jobs: 10, kind: "skill", nearMisses: 0, outsideField: false, score: 1 });
const win = (term: string, inSkills = false): QuickWin => ({ term, importance: 1, inSkills, jobs: 5, line: "a CV line", merged: [], nearMisses: 0, share: 0.2 });

describe("Learn next and Your easiest win (Phase 3, FinalUpskills)", () => {
  it("links a free beginners' course search for the skill", () => {
    expect(courseSearchUrl("SQL")).toBe("https://www.google.com/search?q=free%20SQL%20course%20for%20beginners");
    expect(courseSearchUrl("C++")).toContain("C%2B%2B");
  });

  it("learns next the first move not already added, whatever its case", () => {
    expect(learnNext([move("SQL"), move("Power BI")], new Set(["sql"]))?.term).toBe("Power BI");
    expect(learnNext([], new Set())).toBeNull();
    expect(learnNext([move("SQL")], new Set(["SQL"]))).toBeNull();
  });

  it("offers as the easiest win the first quick win not on the skills list or just added", () => {
    expect(easiestWin([win("Excel", true), win("Data visualisation"), win("Stata")], new Set())?.term).toBe("Data visualisation");
    expect(easiestWin([win("Data visualisation")], new Set(["data visualisation"]))).toBeNull();
    expect(easiestWin([], new Set())).toBeNull();
  });
});

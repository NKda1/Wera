// UPSK-08 (23 Nov): the front card renders with and without the analyst's words.

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { NextMove, QuickWin } from "@/lib/types";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {}, refresh: () => {} }) }));

const { StartCard } = await import("./StartCard");

const move = (term: string, kind: NextMove["kind"], o: Partial<NextMove> = {}): NextMove => ({
  term,
  kind,
  jobs: 3,
  nearMisses: 0,
  score: 6,
  askedBy: [],
  outsideField: false,
  ...o,
});
const win = (term: string, o: Partial<QuickWin> = {}): QuickWin =>
  ({ term, jobs: 2, share: 0.2, line: `Built a model in ${term}`, nearMisses: 0, importance: 2, merged: [], inSkills: false, ...o }) as QuickWin;

const render = (props: Partial<Parameters<typeof StartCard>[0]> = {}) =>
  renderToStaticMarkup(
    createElement(StartCard, {
      moves: [],
      wins: [],
      jobs: 10,
      rescoreJobs: 3,
      allowance: 50,
      win: null,
      winAnchor: (t: string) => `win-${t}`,
      onMove: () => {},
      ...props,
    }),
  );

describe("StartCard", () => {
  it("with the analyst's notes: the summary, each move on one line with its kind, and quick wins to add", () => {
    const html = render({
      summary: "Most of these jobs ask for SQL. Start there.",
      moves: [
        move("SQL", "skill", { evidence: "A project using SQL", askedBy: ["Acme", "Birch"], score: 9 }),
        move("CFA", "qualification", { familyNote: "mostly asset managers", score: 7 }),
      ],
      wins: [win("Excel", { evidence: "Name it in your skills" })],
    });
    expect(html).toContain("Most of these jobs ask for SQL. Start there.");
    expect(html.indexOf("SQL</button>")).toBeLessThan(html.indexOf("CFA</button>"));
    expect(html).toContain("Skill</span>");
    expect(html).toContain("Qualification</span>");
    expect(html).toContain("A project using SQL");
    // Who asks and the family note sit behind "More", in the page but hidden until opened.
    expect(html).toMatch(/hidden=""[^>]*>3 of 10 jobs ask for it · Asked by Acme, Birch</);
    expect(html).toMatch(/hidden=""[^>]*>[^<]*mostly asset managers/);
    expect(html).toContain('aria-label="More about SQL"');
    expect(html).toContain('aria-label="Add Excel to my skills"');
    expect(html).toContain("Name it in your skills");
    expect(html).toContain('id="win-Excel"');
  });

  it("without them: a line saying when the summary comes, and the moves as counted", () => {
    const html = render({ moves: [move("Kafka", "tool")], wins: [win("Docker")] });
    expect(html).toContain("after your next search");
    expect(html).toContain("Kafka");
    expect(html).toContain("Tool</span>");
    expect(html).toContain("3 of 10 jobs ask for it");
    expect(html).toContain('aria-label="Add Docker to my skills"');
  });

  it("shows the heaviest three, the rest behind Show all", () => {
    const html = render({
      moves: [move("A", "skill", { score: 1 }), move("B", "tool", { score: 5 }), move("C", "skill", { score: 4 }), move("D", "skill", { score: 3 }), move("E", "qualification", { score: 2 })],
    });
    expect(html).toContain("Show all (5)");
    for (const t of ["B", "C", "D"]) expect(html).toContain(`>${t}</button>`);
    for (const t of ["A", "E"]) expect(html).not.toContain(`>${t}</button>`);
    expect(render({ moves: [move("A", "skill"), move("B", "tool")] })).not.toContain("Show all");
  });

  it("uses two text sizes at most", () => {
    const html = render({ summary: "S.", moves: [move("SQL", "skill", { evidence: "x" })], wins: [win("Excel")] });
    const sizes = new Set([...html.matchAll(/[\s"]text-(\[\d+px\]|small|body|h1|h2|tag|display|mono)(?=[\s"])/g)].map((m) => m[1]));
    expect([...sizes].sort()).toEqual(["[15px]", "small"]);
  });

  it("an added quick win shows as added, and an empty view says so", () => {
    expect(render({ wins: [win("Excel", { inSkills: true })] })).toContain("Added");
    const empty = render();
    expect(empty).toContain("Nothing missing in this view");
    expect(empty).toContain("None in this view");
  });
});

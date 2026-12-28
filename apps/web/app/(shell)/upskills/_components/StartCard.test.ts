// UPSK-08 (23 Nov): the front card renders with and without the analyst's words.

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { MasterCV, NextMove, QuickWin } from "@/lib/types";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {}, refresh: () => {} }) }));

const { StartCard } = await import("./StartCard");
const { addToCv, addedMessage } = await import("./useAddSkill");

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
      // 20 Dec: the page's one add flow, passed down; stubbed here (the add itself is tested below).
      adder: { added: new Set<string>(), busy: undefined, asking: undefined, note: "", request: () => {}, confirm: () => {}, cancel: () => {}, save: async () => true } as never,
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

  // 4 Dec (M11): a ranked list of six, not a wall of chips — the rest behind Show all, Add all at its head.
  it("quick wins: the six most important with how many jobs ask, the rest behind Show all, and Add all", () => {
    const wins = ["A", "B", "C", "D", "E", "F", "G", "H"].map((t, i) => win(t, { importance: i, jobs: i + 1 }));
    const html = render({ wins });
    for (const t of ["H", "G", "F", "E", "D", "C"]) expect(html).toContain(`aria-label="Add ${t} to my skills"`);
    for (const t of ["A", "B"]) expect(html).not.toContain(`aria-label="Add ${t} to my skills"`);
    expect(html.indexOf('id="win-H"')).toBeLessThan(html.indexOf('id="win-G"'));
    expect(html).toContain("8 jobs");
    expect(html).toContain("Show all (8)");
    expect(html).toContain("Add all (8)");
    // The CV lines stay one disclosure away, closed until asked.
    expect(html).toMatch(/aria-expanded="false"[^>]*>Where your CV shows them/);
    const few = render({ wins: [win("Excel"), win("SQL", { inSkills: true })] });
    expect(few).not.toContain("Show all");
    expect(few).not.toContain("Add all"); // one left to add: its own button says it
  });

  it("a chart's click on a win past the first six shows them all", () => {
    const wins = ["A", "B", "C", "D", "E", "F", "G"].map((t, i) => win(t, { importance: 10 - i }));
    expect(render({ wins, win: "G" })).toContain('id="win-G"');
    expect(render({ wins, win: null })).not.toContain('id="win-G"');
  });

  // 4 Dec (M7): the chips' add is the shared `useAddSkill` now; what it saves and says is unchanged.
  it("a chip's add saves the skill through the shared hook, with the toast it always had", async () => {
    const cv = { version: 2, skills: [{ name: "Python" }], experience: [] } as unknown as MasterCV;
    const deps = { getCv: vi.fn(async () => cv), putCv: vi.fn(async (_: MasterCV) => ({})) };
    expect(addedMessage(await addToCv(deps, ["Excel"]))).toBe("Added Excel to your skills. Re-scoring your jobs against it…");
    expect(deps.putCv.mock.calls[0][0].skills).toEqual([{ name: "Python" }, { name: "Excel" }]);
    expect(addedMessage(await addToCv(deps, ["python"]))).toBe("python is in your skills already.");
    expect(deps.putCv).toHaveBeenCalledTimes(1);
    expect(render({ wins: [win("Excel")] })).toContain('aria-label="Add Excel to my skills"');
  });
});

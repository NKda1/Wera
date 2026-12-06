import { describe, expect, it } from "vitest";
import type { Coverage, KeywordCategory, MasterCV, NextMove, QuickWin, SkillDemand, Upskill, UpskillsReport } from "./types";
import {
  STATUSES,
  askCounts,
  asksFor,
  filtersHref,
  focusCategory,
  focusStatus,
  gapNotes,
  importanceOf,
  missingOnly,
  mostlyPoor,
  MOVE_KINDS,
  moveDetails,
  moveLine,
  movesInView,
  parseFilters,
  pickView,
  rankMoves,
  rankWins,
  rescoreNote,
  scope,
  shareOf,
  toggleMissingOnly,
  toggleQuickWins,
  WINS_SHOWN,
  winsInView,
  winsToAdd,
  weighted,
  withLine,
  withSkill,
  withSkills,
} from "./upskills";

const cov = (o: Partial<Coverage> = {}): Coverage => ({ covered: 0, quickWins: 0, missing: 0, nearCovered: 0, nearQuickWins: 0, nearMissing: 0, ...o });
const row = (term: string, status: SkillDemand["status"], o: Partial<SkillDemand> = {}): SkillDemand => ({
  term,
  status,
  category: "tool",
  jobs: 1,
  nearMisses: 0,
  share: 0.1,
  importance: 1,
  nearImportance: 0,
  poor: 0,
  ...o,
});
const gap = (term: string, category: KeywordCategory = "tool"): Upskill => ({
  term,
  category,
  spellings: [term],
  merged: [],
  jobs: 1,
  nearMisses: 0,
  share: 0.1,
  requiredShare: 1,
  score: 1,
  poor: 0,
  trend: "steady" as const,
  recent: 0,
  previous: 0,
  closeTo: [],
  examples: [],
  nearMissExamples: [],
  families: [],
  outsideField: false,
});

const move = (term: string, kind: NextMove["kind"], o: Partial<NextMove> = {}): NextMove => ({
  term,
  kind,
  jobs: 3,
  nearMisses: 0,
  score: 6,
  askedBy: ["Acme"],
  outsideField: false,
  ...o,
});

const report: UpskillsReport = {
  windowDays: 60,
  version: "v1",
  families: [],
  jobsConsidered: 10,
  missing: [gap("Kafka")],
  quickWins: [],
  demand: [row("Python", "covered", { jobs: 8 }), row("Kafka", "missing", { jobs: 3 })],
  coverage: cov({ covered: 8, missing: 3 }),
  byCategory: [{ category: "tool", ...cov({ covered: 8, missing: 3 }) }],
  withNearMisses: {
    nearMisses: 4,
    jobsConsidered: 10,
    nearWeight: 0.5,
    missing: [{ ...gap("Kafka"), nearMisses: 4 }, gap("Bloomberg Terminal", "tool")],
    quickWins: [],
    demand: [
      row("Python", "covered", { jobs: 8, nearMisses: 2, importance: 8, nearImportance: 1 }),
      row("Kafka", "missing", { jobs: 3, nearMisses: 4, importance: 4.5, nearImportance: 3, poor: 5 }),
      row("Bloomberg Terminal", "missing", { jobs: 0, nearMisses: 4, importance: 0, nearImportance: 2.5 }),
    ],
    coverage: cov({ covered: 8, missing: 3, nearCovered: 2, nearMissing: 8 }),
    byCategory: [{ category: "tool", ...cov({ covered: 8, missing: 3, nearCovered: 2, nearMissing: 8 }) }],
    nextMoves: [move("Kafka", "tool", { nearMisses: 4 }), move("Bloomberg Terminal", "tool")],
  },
  nextMoves: [move("Kafka", "tool")],
  rescoreJobs: 4,
};

describe("the URL", () => {
  it("reads the defaults, and a missing-only view", () => {
    expect(parseFilters({})).toEqual({ days: 60, category: "all", near: true, show: STATUSES, family: null });
    expect(parseFilters({ view: "missing" }).show).toEqual(["missing"]);
    expect(parseFilters({ view: "missing,quick_win", near: "0", days: "30", category: "tool" })).toEqual({
      days: 30,
      category: "tool",
      near: false,
      show: ["quick_win", "missing"],
      family: null,
    });
    expect(parseFilters({ view: "nonsense", days: "7", category: "x" })).toEqual({ days: 60, category: "all", near: true, show: STATUSES, family: null });
    // UPSK-07 (21 Nov): one kind of role, kept in the address; anything that isn't a family id is ignored.
    expect(parseFilters({ family: "quantitative" }).family).toBe("quantitative");
    expect(parseFilters({ family: "Robert'); drop" }).family).toBeNull();
    expect(filtersHref(parseFilters({ family: "quantitative" }))).toBe("/upskills?days=60&family=quantitative");
  });

  it("round-trips, leaving defaults out", () => {
    expect(filtersHref(parseFilters({}))).toBe("/upskills?days=60");
    const f = parseFilters({ view: "quick_win,missing", near: "0", days: "90", category: "methodology" });
    expect(filtersHref(f)).toBe("/upskills?days=90&category=methodology&near=0&view=quick_win,missing");
    expect(parseFilters(Object.fromEntries(new URLSearchParams(filtersHref(f).split("?")[1])))).toEqual(f);
  });
});

describe("the status controls", () => {
  it("'Only what I'm missing' hides covered skills, and quick wins are optional", () => {
    const on = toggleMissingOnly(STATUSES);
    expect(on).toEqual(["missing"]);
    expect(missingOnly(on)).toBe(true);
    expect(toggleQuickWins(on)).toEqual(["quick_win", "missing"]);
    expect(missingOnly(toggleQuickWins(on))).toBe(true);
    expect(toggleMissingOnly(["quick_win", "missing"])).toEqual(STATUSES);
    expect(missingOnly(STATUSES)).toBe(false);
  });

  it("a click on a status shows only it, and a second click shows everything", () => {
    expect(focusStatus(STATUSES, "covered")).toEqual(["covered"]);
    expect(focusStatus(["covered"], "covered")).toEqual(STATUSES);
    expect(focusStatus(["covered"], "missing")).toEqual(["missing"]);
    expect(focusCategory("all", "tool")).toBe("tool");
    expect(focusCategory("tool", "tool")).toBe("all");
  });
});

describe("the views", () => {
  it("switch the charts with the near misses, not only the table", () => {
    const without = pickView(report, false);
    const withNear = pickView(report, true);
    expect(without.nearMisses).toBe(0);
    expect(askCounts(without.coverage)).toEqual({ list: 11, near: 0 });
    expect(withNear.nearMisses).toBe(4);
    expect(askCounts(withNear.coverage)).toEqual({ list: 11, near: 10 });
    expect(withNear.demand.map((d) => d.term)).toContain("Bloomberg Terminal");
    // The list's side is the same in both views: near misses never change the scored counts.
    expect(askCounts(withNear.coverage).list).toBe(askCounts(without.coverage).list);
  });

  it("falls back to the scored view when no near miss was read", () => {
    expect(pickView({ ...report, withNearMisses: undefined }, true).demand).toEqual(report.demand);
  });

  it("reads a report from an agent older than its charts", () => {
    const old = { ...report, withNearMisses: { nearMisses: 4, missing: report.withNearMisses!.missing } } as unknown as UpskillsReport;
    const v = pickView(old, true);
    expect(v.demand).toEqual(report.demand);
    expect(v.quickWins).toEqual([]);
    expect(v.missing).toHaveLength(2);
    expect(v.nearMisses).toBe(0); // no near-miss chart data, so the charts don't claim any
    const bare = { covered: 2, quickWins: 1, missing: 1 } as Coverage;
    expect(askCounts(bare)).toEqual({ list: 4, near: 0 });
    expect(importanceOf({ term: "x", jobs: 3, share: 0, status: "missing" } as SkillDemand)).toBe(3);
  });

  it("weighs a near-miss ask at the view's weight", () => {
    const c = pickView(report, true).coverage;
    expect(weighted(c, "missing", 0.5)).toBe(3 + 4);
    expect(weighted(c, "covered", 0.5)).toBe(8 + 1);
    expect(shareOf(c, ["missing"], 0.5)).toBeCloseTo(7 / 16);
    expect(shareOf(c, STATUSES, 0.5)).toBeCloseTo(1);
    expect(shareOf(cov(), STATUSES, 0.5)).toBe(0);
  });
});

describe("scoping", () => {
  const view = pickView(report, true);

  it("'Only what I'm missing' scopes the charts and lists, and hides covered skills", () => {
    const s = scope(view, { category: "all", show: ["missing"] });
    expect(s.demand.map((d) => d.term)).toEqual(["Kafka", "Bloomberg Terminal"]);
    expect(s.missing.map((u) => u.term)).toEqual(["Kafka", "Bloomberg Terminal"]);
    expect(s.quickWins).toEqual([]);
    // The figures still count the whole category.
    expect(s.top).toHaveLength(3);
    expect(s.shownOnCv).toBe(1);
  });

  it("a covered-only view lists no gaps", () => {
    const s = scope(view, { category: "all", show: ["covered"] });
    expect(s.demand.map((d) => d.term)).toEqual(["Python"]);
    expect(s.missing).toEqual([]);
    expect(s.qualifications).toEqual([]);
  });

  it("a category scopes everything, and an empty one reads as zero", () => {
    expect(scope(view, { category: "methodology", show: STATUSES }).demand).toEqual([]);
    expect(askCounts(scope(view, { category: "methodology", show: STATUSES }).coverage)).toEqual({ list: 0, near: 0 });
    expect(scope(view, { category: "tool", show: STATUSES }).coverage).toBe(view.byCategory[0]);
  });

  it("'other' holds the skills the posts gave no kind", () => {
    const untyped = { ...view, demand: [row("Docker", "missing", { category: undefined })], byCategory: [{ category: "other" as const, ...cov({ missing: 1 }) }] };
    const s = scope(untyped, { category: "other", show: STATUSES });
    expect(s.demand.map((d) => d.term)).toEqual(["Docker"]);
    expect(askCounts(s.coverage).list).toBe(1);
    expect(parseFilters({ category: "other" }).category).toBe("other");
  });

  it("the biggest gap is the most important missing skill", () => {
    expect(scope(view, { category: "all", show: STATUSES }).biggestGap?.term).toBe("Kafka");
  });
});

describe("importance", () => {
  it("adds both sources, and marks a skill asked mostly by poor matches", () => {
    expect(importanceOf(report.withNearMisses!.demand[1])).toBe(7.5);
    expect(mostlyPoor({ poor: 5, jobs: 3, nearMisses: 4 })).toBe(true);
    expect(mostlyPoor({ poor: 2, jobs: 3, nearMisses: 1 })).toBe(false);
  });
});

describe("gapNotes (UPSK-08)", () => {
  it("says what would close the gap, who asks, and the spellings merged in", () => {
    expect(gapNotes({ term: "dbt", evidence: " A project using dbt ", familyNote: "mostly data roles", merged: ["Data Build Tool", "dbt", "Data Build Tool"] })).toEqual({
      evidence: "A project using dbt",
      who: "mostly data roles",
      also: "also written as Data Build Tool",
    });
  });
  it("is empty before the analyst has labelled the term", () => {
    expect(gapNotes({ term: "Kafka", merged: [] })).toEqual({ evidence: null, who: null, also: null });
    expect(gapNotes({ term: "Kafka" })).toEqual({ evidence: null, who: null, also: null });
  });
});

// UPSK-08 (23 Nov): the front card — next moves, and quick wins added to the skills list.
describe("the next moves", () => {
  it("follow the near-miss switch, and an older agent's report has none", () => {
    expect(pickView(report, false).nextMoves.map((m) => m.term)).toEqual(["Kafka"]);
    expect(pickView(report, true).nextMoves.map((m) => m.term)).toEqual(["Kafka", "Bloomberg Terminal"]);
    const old = { ...report, nextMoves: undefined, withNearMisses: undefined } as unknown as UpskillsReport;
    expect(pickView(old, false).nextMoves).toEqual([]);
  });

  it("run heaviest first, the agent's order kept between equals, three in view until Show all", () => {
    const moves = [move("SQL", "skill", { score: 4 }), move("CFA", "qualification", { score: 9 }), move("Valuation", "skill", { score: 4 }), move("Bloomberg", "tool", { score: 6 })];
    expect(rankMoves(moves).map((m) => m.term)).toEqual(["CFA", "Bloomberg", "SQL", "Valuation"]);
    const few = movesInView(moves, false);
    expect(few.shown.map((m) => m.term)).toEqual(["CFA", "Bloomberg", "SQL"]);
    expect([few.more, few.total]).toEqual([1, 4]);
    const every = movesInView(moves, true);
    expect([every.shown.length, every.more]).toEqual([4, 0]);
    expect(movesInView(moves.slice(0, 2), false).more).toBe(0);
    expect(MOVE_KINDS).toEqual({ qualification: "Qualification", tool: "Tool", skill: "Skill" });
  });

  it("say what would close the gap, or how many ask until the analyst has; the rest behind More", () => {
    const sql = move("SQL", "skill", { jobs: 4, evidence: " A project using SQL ", askedBy: ["Acme", "Birch"], familyNote: "mostly data roles" });
    expect(moveLine(sql, 40)).toBe("A project using SQL");
    expect(moveDetails(sql, 40)).toEqual(["4 of 40 jobs ask for it", "Asked by Acme, Birch", "mostly data roles"]);
    const bare = move("Kafka", "tool", { jobs: 1, askedBy: [] });
    expect(moveLine(bare, 40)).toBe("1 of 40 jobs asks for it");
    expect(moveDetails(bare, 40)).toEqual([]);
    expect(asksFor({ jobs: 4, nearMisses: 9 }, 40)).toBe("4 jobs on your list and 9 you nearly matched ask for it");
    expect(asksFor({ jobs: 1, nearMisses: 0 }, 1)).toBe("1 of 1 job asks for it");
  });
});

describe("Add to my skills", () => {
  const cv = { version: 3, skills: [{ name: "Python" }, { name: "Excel", aliases: ["MS Excel"] }] } as unknown as MasterCV;

  it("adds to the end of the skills list and deletes nothing", () => {
    const next = withSkill(cv, " Bloomberg Terminal ");
    expect(next.skills).toEqual([{ name: "Python" }, { name: "Excel", aliases: ["MS Excel"] }, { name: "Bloomberg Terminal" }]);
    expect(cv.skills).toHaveLength(2); // the CV it was given is untouched
  });

  it("saves nothing when the list already names it, as a name or an alias", () => {
    expect(withSkill(cv, "python")).toBe(cv);
    expect(withSkill(cv, "ms excel")).toBe(cv);
    expect(withSkill(cv, "  ")).toBe(cv);
  });

  it("joins the group its kind already sits in on a CV that groups its skills (6 Dec)", () => {
    const grouped = {
      version: 3,
      skills: [
        { name: "Python", group: "Languages" },
        { name: "Docker", group: "Infrastructure" },
        { name: "PostgreSQL", group: "Data" },
        { name: "LangChain", group: "AI & agents" },
      ],
    } as unknown as MasterCV;
    const added = (term: string) => withSkill(grouped, term).skills.at(-1);
    expect(added("MySQL")).toEqual({ name: "MySQL", group: "Data" });
    expect(added("Kafka")).toEqual({ name: "Kafka", group: "Data" });
    expect(added("Kubernetes")).toEqual({ name: "Kubernetes", group: "Infrastructure" });
    expect(added("AWS Lambda")).toEqual({ name: "AWS Lambda", group: "Infrastructure" });
    expect(added("PyTorch")).toEqual({ name: "PyTorch", group: "AI & agents" });
    expect(added("Go")).toEqual({ name: "Go", group: "Languages" });
    expect(added("Stakeholder management")).toEqual({ name: "Stakeholder management", group: "Other skills" });
    expect(withSkill(grouped, "Figma", "Design").skills.at(-1)).toEqual({ name: "Figma", group: "Design" });
    expect(withSkill(grouped, "Figma", null).skills.at(-1)).toEqual({ name: "Figma" });
  });

  it("adds no group to a CV laid out as one list", () => {
    expect(withSkill(cv, "MySQL").skills.at(-1)).toEqual({ name: "MySQL" });
  });

  it("says the shortlist is re-scored, within today's limit", () => {
    expect(rescoreNote(4, 60)).toBe(
      "Adding a skill changes your CV, so WERA re-scores your shortlist: about 4 jobs you're acting on. That's within today's scoring limit. The rest of your jobs are offered for re-scoring on the Jobs screen.",
    );
    expect(rescoreNote(12, 5)).toMatch(/Today's limit allows 5 more; the rest wait\./);
    expect(rescoreNote(3, 0)).toMatch(/used up, so they wait for tomorrow/);
    expect(rescoreNote(1, null)).toMatch(/about 1 job you're acting on\. The rest/);
  });
});

describe("adding several skills, and a line (4 Dec, M7)", () => {
  const role = (id: string, n: number) => ({ id, title: `Role ${id}`, org: "Org", start: "2024-01", end: "present", bullets: Array.from({ length: n }, (_, i) => ({ id: `${id}-0${i + 1}`, text: `Line ${i + 1}`, tags: [] })) });
  const cv = { version: 3, skills: [{ name: "Python" }], experience: [role("exp-a", 1), role("exp-b", 2)] } as unknown as MasterCV;
  const nextId = (r: { id: string; bullets: unknown[] }) => `${r.id}-0${r.bullets.length + 1}`;

  it("adds each new skill once, in order, and gives the same CV back when none is new", () => {
    expect(withSkills(cv, ["SQL", "python", "Excel", "sql"]).skills).toEqual([{ name: "Python" }, { name: "SQL" }, { name: "Excel" }]);
    expect(withSkills(cv, ["Python", " "])).toBe(cv);
  });

  it("appends the line to the chosen role only, with the editor's next id", () => {
    const next = withLine(cv, "exp-b", "  Built dashboards in Tableau. ", nextId);
    expect(next.experience[1].bullets.at(-1)).toEqual({ id: "exp-b-03", text: "Built dashboards in Tableau.", tags: [] });
    expect(next.experience[0]).toBe(cv.experience[0]);
    expect(cv.experience[1].bullets).toHaveLength(2); // the CV it was given is untouched
  });

  it("changes nothing for a blank line or a role the CV no longer has", () => {
    expect(withLine(cv, "exp-b", "  ", nextId)).toBe(cv);
    expect(withLine(cv, "exp-gone", "A line.", nextId)).toBe(cv);
  });
});

describe("compact quick wins (4 Dec, M11)", () => {
  const win = (term: string, importance: number, o: Partial<QuickWin> = {}) =>
    ({ term, jobs: 2, share: 0.1, line: "", nearMisses: 0, importance, merged: [], inSkills: false, ...o }) as QuickWin;
  const wins = ["A", "B", "C", "D", "E", "F", "G", "H"].map((t, i) => win(t, 10 - i));

  it("ranks by importance, then jobs, keeping the agent's order on a tie", () => {
    expect(rankWins([win("x", 1), win("y", 3), win("z", 1, { jobs: 5 })]).map((w) => w.term)).toEqual(["y", "z", "x"]);
  });

  it("shows six, the rest on Show all, and all of them when a chart points past the six", () => {
    expect(WINS_SHOWN).toBe(6);
    const top = winsInView(wins, false);
    expect(top.shown.map((w) => w.term)).toEqual(["A", "B", "C", "D", "E", "F"]);
    expect([top.more, top.total]).toEqual([2, 8]);
    expect(winsInView(wins, true).shown).toHaveLength(8);
    expect(winsInView(wins, false, WINS_SHOWN, "H").shown).toHaveLength(8);
    expect(winsInView(wins, false, WINS_SHOWN, "B").shown).toHaveLength(6);
  });

  it("Add all takes the wins neither listed nor added on the page", () => {
    expect(winsToAdd([win("A", 1), win("B", 2, { inSkills: true }), win("C", 3)], new Set(["A"]))).toEqual(["C"]);
  });
});

// 3 Dec: the Upskills AI summary — the switch, when the panel asks the agent, what it draws — and
// the new-CV empty state. Plain Node: effects don't run under renderToStaticMarkup, so the
// fetching rules are tested on the logic the panel runs (`summaryState.ts`).

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { Coverage, MasterCV, SkillDemand, Upskill, UpskillsAiSummary, UpskillsAiSummaryState, UpskillsLine, UpskillsReport } from "@/lib/types";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {}, refresh: () => {} }) }));
// The lazy panel stands in as a marker, so the board's render says whether it would load.
vi.mock("next/dynamic", () => ({
  default: () =>
    function LazyPanel(props: { version: string }) {
      return createElement("div", { "data-ai-summary": props.version });
    },
}));

const { loadSummary, notSearchedYet, pts, quickWinsToAdd, rewriteSummary, saveSummaryAuto, suggestLine, winBadge } = await import("./summaryState");
const { AiSummaryCard, HaveDialog } = await import("./AiSummary");
const { addToCv, addedMessage } = await import("./useAddSkill");
const { nextBulletId } = await import("../../cv/_components/RolesSection");
const { UpskillsBoard } = await import("./UpskillsBoard");

const summary = (o: Partial<UpskillsAiSummary> = {}): UpskillsAiSummary => ({
  version: "v1",
  overview: "Your CV shows the core of these roles; two tools would close most of the gap.",
  wins: [
    { term: "SQL", status: "quick_win", action: "Add SQL to your skills list.", whereOnCv: "Skills", upliftPts: 2.35, jobs: 7 },
    { term: "Tableau", status: "missing", action: "Build one dashboard and name it.", whereOnCv: "Projects", upliftPts: 3, jobs: 1 },
  ],
  combinedUpliftPts: 5.36,
  baselinePct: 61.6,
  model: "GPT-6 Luna",
  createdAt: "2026-12-03T10:00:00Z",
  ...o,
});

const deps = (state: UpskillsAiSummaryState, written = summary({ version: "new" })) => ({
  get: vi.fn(async () => state),
  post: vi.fn(async () => written),
});

const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'");

describe("the AI summary switch", () => {
  it("shows the change at once and saves it through settings", async () => {
    const set = vi.fn();
    const save = vi.fn(async () => ({ upskillsSummaryAuto: true }));
    const toast = vi.fn();
    expect(await saveSummaryAuto(true, { set, save, toast })).toBe(true);
    expect(save).toHaveBeenCalledWith({ upskillsSummaryAuto: true });
    expect(set.mock.calls).toEqual([[true], [true]]);
    expect(toast).not.toHaveBeenCalled();
  });

  it("puts the switch back and says why when saving fails", async () => {
    const set = vi.fn();
    const save = vi.fn(async () => {
      throw new Error("Can't reach the WERA server. Is it still running?");
    });
    const toast = vi.fn();
    expect(await saveSummaryAuto(true, { set, save, toast })).toBe(false);
    expect(set.mock.calls).toEqual([[true], [false]]);
    expect(toast).toHaveBeenCalledWith({ tone: "error", message: "Can't reach the WERA server. Is it still running?" });
  });
});

describe("when the panel asks the agent", () => {
  it("shows a current summary without writing one", async () => {
    const d = deps({ stale: false, summary: summary() });
    const views: string[] = [];
    await loadSummary("v1", d, (v) => views.push(v.kind), new Map());
    expect(d.get).toHaveBeenCalledTimes(1);
    expect(d.post).not.toHaveBeenCalled();
    expect(views).toEqual(["loading", "ready"]);
  });

  it("writes one when there is none, and when the kept one is stale", async () => {
    const none = deps({ stale: false });
    const shown: unknown[] = [];
    await loadSummary("v1", none, (v) => shown.push(v), new Map());
    expect(none.post).toHaveBeenCalledTimes(1);
    expect(none.post).toHaveBeenCalledWith(false); // a load takes the kept one if the agent has it
    expect(shown.map((v) => (v as { kind: string }).kind)).toEqual(["loading", "writing", "ready"]);

    const old = summary({ version: "v0" });
    const stale = deps({ stale: true, summary: old });
    const views: unknown[] = [];
    await loadSummary("v1", stale, (v) => views.push(v), new Map());
    expect(stale.post).toHaveBeenCalledTimes(1);
    // The old summary stays on screen while the new one is written.
    expect(views[1]).toEqual({ kind: "writing", previous: old });
  });

  it("writes once per version in a page session, however often it loads", async () => {
    const cache = new Map();
    const d = deps({ stale: true, summary: summary({ version: "v0" }) });
    await Promise.all([loadSummary("v1", d, () => {}, cache), loadSummary("v1", d, () => {}, cache)]);
    await loadSummary("v1", d, () => {}, cache);
    expect(d.post).toHaveBeenCalledTimes(1);
    // A new report version — the page's poll moved it — writes again, once.
    await loadSummary("v2", d, () => {}, cache);
    await loadSummary("v2", d, () => {}, cache);
    expect(d.post).toHaveBeenCalledTimes(2);
  });

  it("doesn't retry a failed write by itself; Refresh and Try again do", async () => {
    const cache = new Map();
    const d = {
      get: vi.fn(async () => ({ stale: false })),
      post: vi.fn(async (): Promise<UpskillsAiSummary> => {
        throw new Error("This week's AI budget is spent.");
      }),
    };
    const views: unknown[] = [];
    await loadSummary("v1", d, (v) => views.push(v), cache);
    await loadSummary("v1", d, (v) => views.push(v), cache);
    expect(d.post).toHaveBeenCalledTimes(1);
    expect(views.at(-1)).toEqual({ kind: "error", message: "This week's AI budget is spent.", previous: undefined });

    d.post.mockResolvedValueOnce(summary());
    await rewriteSummary("v1", d, (v) => views.push(v), undefined, cache);
    expect(d.post).toHaveBeenCalledTimes(2);
    expect(d.post).toHaveBeenLastCalledWith(true); // Retry and Refresh ask for a new one
    expect(views.at(-1)).toEqual({ kind: "ready", summary: summary() });
  });

  it("says so when it can't read the kept summary, and writes nothing", async () => {
    const d = { get: vi.fn(async (): Promise<UpskillsAiSummaryState> => Promise.reject(new Error("The agent is busy."))), post: vi.fn() };
    const views: unknown[] = [];
    await loadSummary("v1", d, (v) => views.push(v), new Map());
    expect(d.post).not.toHaveBeenCalled();
    expect(views.at(-1)).toEqual({ kind: "error", message: "The agent is busy." });
  });
});

describe("the panel", () => {
  const now = new Date("2026-12-03T12:00:00Z");
  const render = (view: Parameters<typeof AiSummaryCard>[0]["view"]) => renderToStaticMarkup(createElement(AiSummaryCard, { view, onRefresh: () => {}, now }));

  it("formats points to one decimal and badges each win", () => {
    expect(pts(2.35)).toBe("+2.4");
    expect(pts(3)).toBe("+3.0");
    expect(winBadge("quick_win")).toBe("Quick win");
    expect(winBadge("missing")).toBe("New skill");
  });

  it("draws a summary: overview, baseline, wins, the combined line and who wrote it", () => {
    const t = text(render({ kind: "ready", summary: summary() }));
    expect(t).toContain("two tools would close most of the gap");
    expect(t).toContain("Your skills list covers about 62% of what these jobs ask for today.");
    expect(t).toContain("SQL+2.4 pts ATSQuick win");
    expect(t).toContain("Tableau+3.0 pts ATSNew skill");
    expect(t).toContain("Where: Skills");
    expect(t).toContain("7 jobs ask for it");
    expect(t).toContain("1 job asks for it");
    expect(t).toContain("Add all 2 → about +5.4 pts");
    expect(t).toContain("Written 2 hours ago");
    // 6 Dec (M24): the model is telemetry, never shown.
    expect(t).not.toContain("GPT-6 Luna");
    expect(t).toContain("Refresh");
  });

  it("shows a skeleton while writing, and a calm error with a retry", () => {
    const writing = text(render({ kind: "writing" }));
    expect(writing).toContain("Writing your summary…");
    expect(writing).not.toContain("Refresh");

    const failed = text(render({ kind: "error", message: "This week's AI budget is spent." }));
    expect(failed).toContain("This week's AI budget is spent.");
    expect(failed).toContain("Try again");
  });
});

// ---- 4 Dec (M7): Luna recommends, and adds on request ----

const role = (id: string, title: string, n: number) => ({
  id,
  title,
  org: "Northwind",
  start: "2024-01",
  end: "present",
  bullets: Array.from({ length: n }, (_, i) => ({ id: `${id}-0${i + 1}`, text: `Did thing ${i + 1}.`, tags: [] })),
});
const savedCv = (): MasterCV =>
  ({
    version: 4,
    person: { name: "A Person", location: "London", links: [] },
    experience: [role("exp-a", "Analyst", 2), role("exp-b", "Intern", 1)],
    projects: [],
    education: [],
    skills: [{ name: "Python" }],
    languages: [],
  }) as unknown as MasterCV;
const cvDeps = (cv = savedCv()) => ({ getCv: vi.fn(async () => cv), putCv: vi.fn(async (_: MasterCV) => ({ version: 5, clearedJobs: 0 })) });
const luna = (o: Partial<UpskillsLine> = {}): UpskillsLine => ({ term: "Tableau", line: "Built weekly dashboards in Tableau.", roleId: "exp-b", model: "GPT-6 Luna", ...o });

describe("adding from the summary", () => {
  it("a quick win's Add to skills saves the CV once with the skill on the end, and nothing else", async () => {
    const d = cvDeps();
    const got = await addToCv(d, ["SQL"]);
    expect(d.putCv).toHaveBeenCalledTimes(1);
    const saved = d.putCv.mock.calls[0][0];
    expect(saved.skills).toEqual([{ name: "Python" }, { name: "SQL" }]);
    expect(saved.experience).toEqual(savedCv().experience);
    expect(addedMessage(got)).toBe("Added SQL to your skills. Re-scoring your jobs against it…");
  });

  it("a new skill never saves without the confirm: asking and Luna's line only read", async () => {
    const d = { ...cvDeps(), line: vi.fn(async () => luna()) };
    const ask = text(renderToStaticMarkup(createElement(HaveDialog, { view: { step: "ask", term: "Tableau" }, busy: false, onChange: () => {}, onYes: () => {}, onSave: () => {}, onClose: () => {} })));
    expect(ask).toContain("Do you have Tableau?");
    expect(ask).toContain("nothing is saved until you press Save");
    expect(ask).not.toContain("Add skill only");
    expect(d.line).not.toHaveBeenCalled();

    const views: unknown[] = [];
    await suggestLine("Tableau", d, (v) => views.push(v));
    expect(d.line).toHaveBeenCalledWith("Tableau");
    expect(views).toEqual([
      { step: "writing", term: "Tableau" },
      {
        step: "edit",
        term: "Tableau",
        line: "Built weekly dashboards in Tableau.",
        roleId: "exp-b",
        roles: [
          { id: "exp-a", label: "Analyst at Northwind" },
          { id: "exp-b", label: "Intern at Northwind" },
        ],
        model: "GPT-6 Luna",
      },
    ]);
    expect(d.putCv).not.toHaveBeenCalled();
  });

  it("Save adds the skill and the edited line to the chosen role in one save; Add skill only adds just the skill", async () => {
    const d = cvDeps();
    const got = await addToCv(d, ["Tableau"], { roleId: "exp-a", text: " Built dashboards for the team in Tableau. ", nextId: nextBulletId });
    expect(d.putCv).toHaveBeenCalledTimes(1);
    const saved = d.putCv.mock.calls[0][0];
    expect(saved.skills.map((s) => s.name)).toEqual(["Python", "Tableau"]);
    expect(saved.experience[0].bullets.at(-1)).toEqual({ id: "exp-a-03", text: "Built dashboards for the team in Tableau.", tags: [] });
    expect(saved.experience[1]).toEqual(savedCv().experience[1]); // Luna's role, not chosen: untouched
    expect(addedMessage(got)).toBe("Added Tableau to your skills and a line under Analyst. Re-scoring your jobs against it…");

    const only = cvDeps();
    await addToCv(only, ["Tableau"]);
    expect(only.putCv.mock.calls[0][0].experience).toEqual(savedCv().experience);
  });

  it("a failed line still offers the skill alone, with the error; a role the CV lost falls back to the first", async () => {
    const failing = { getCv: vi.fn(async () => savedCv()), line: vi.fn(async (): Promise<UpskillsLine> => Promise.reject(new Error("Add a role under Experience first."))) };
    const views: { step: string }[] = [];
    await suggestLine("Tableau", failing, (v) => views.push(v));
    expect(views.at(-1)).toEqual({ step: "failed", term: "Tableau", message: "Add a role under Experience first." });
    const failed = text(renderToStaticMarkup(createElement(HaveDialog, { view: views.at(-1) as never, busy: false, onChange: () => {}, onYes: () => {}, onSave: () => {}, onClose: () => {} })));
    expect(failed).toContain("Luna couldn't suggest a line this time. Add a role under Experience first.");
    expect(failed).toContain("Add skill only");
    expect(failed).not.toContain("Save");

    const moved: { step: string; roleId?: string }[] = [];
    await suggestLine("Tableau", { getCv: async () => savedCv(), line: async () => luna({ roleId: "exp-gone" }) }, (v) => moved.push(v));
    expect(moved.at(-1)?.roleId).toBe("exp-a");
  });

  it("the edit step shows the line to edit, the role picker on Luna's role, and Save", () => {
    const html = renderToStaticMarkup(
      createElement(HaveDialog, {
        view: { step: "edit", term: "Tableau", line: "Built weekly dashboards in Tableau.", roleId: "exp-b", roles: [{ id: "exp-a", label: "Analyst at Northwind" }, { id: "exp-b", label: "Intern at Northwind" }], model: "GPT-6 Luna" },
        note: "Adding a skill changes your CV, so WERA re-scores your shortlist.",
        busy: false,
        onChange: () => {},
        onYes: () => {},
        onSave: () => {},
        onClose: () => {},
      }),
    );
    expect(html).toMatch(/<textarea[^>]*>Built weekly dashboards in Tableau.<\/textarea>/);
    expect(html).toMatch(/<option value="exp-b" selected="">Intern at Northwind<\/option>/);
    const t = text(html);
    expect(t).toContain("A line for Tableau");
    expect(t).toContain("WERA re-scores your shortlist");
    expect(t).toContain("Add skill only");
    expect(t).toContain("Save");
  });

  it("Add all adds only the quick wins not added yet, in one save, skipping one the CV lists", async () => {
    const s = summary({
      wins: [
        { term: "SQL", status: "quick_win", action: "", whereOnCv: "", upliftPts: 2, jobs: 3 },
        { term: "Python", status: "quick_win", action: "", whereOnCv: "", upliftPts: 1, jobs: 2 },
        { term: "Excel", status: "quick_win", action: "", whereOnCv: "", upliftPts: 1, jobs: 2 },
        { term: "Tableau", status: "missing", action: "", whereOnCv: "", upliftPts: 3, jobs: 1 },
      ],
    });
    const terms = quickWinsToAdd(s, new Set(["Excel"]));
    expect(terms).toEqual(["SQL", "Python"]);
    const d = cvDeps();
    const got = await addToCv(d, terms);
    expect(d.putCv).toHaveBeenCalledTimes(1);
    expect(d.putCv.mock.calls[0][0].skills).toEqual([{ name: "Python" }, { name: "SQL" }]);
    expect(got).toEqual({ added: ["SQL"], already: ["Python"] });
    expect(quickWinsToAdd(s, new Set(["SQL", "Python", "Excel"]))).toEqual([]);
  });

  it("saves nothing when every skill is listed already", async () => {
    const d = cvDeps();
    expect(addedMessage(await addToCv(d, ["python"]))).toBe("python is in your skills already.");
    expect(d.putCv).not.toHaveBeenCalled();
  });

  it("the card offers Add to skills, I have this, Add all quick wins, and Added once added", () => {
    const now = new Date("2026-12-03T12:00:00Z");
    const draw = (added: string[]) =>
      text(
        renderToStaticMarkup(
          createElement(AiSummaryCard, { view: { kind: "ready", summary: summary() }, onRefresh: () => {}, now, actions: { added: new Set(added), onAdd: () => {}, onHave: () => {} } }),
        ),
      );
    const fresh = draw([]);
    expect(fresh).toContain("Add to skills");
    expect(fresh).toContain("I have this: Tableau");
    expect(fresh).toContain("Add all quick wins");
    const done = draw(["SQL", "Tableau"]);
    expect(done).not.toContain("Add to skills");
    expect(done).not.toContain("I have this");
    expect(done).not.toContain("Add all quick wins"); // its one quick win is added
    expect(done.match(/Added/g)).toHaveLength(2);
  });
});

const cov = (o: Partial<Coverage> = {}): Coverage => ({ covered: 0, quickWins: 0, missing: 0, nearCovered: 0, nearQuickWins: 0, nearMissing: 0, ...o });
const row = (term: string, status: SkillDemand["status"]): SkillDemand => ({
  term,
  status,
  category: "tool",
  jobs: 3,
  nearMisses: 0,
  share: 0.3,
  importance: 3,
  nearImportance: 0,
  poor: 0,
});
const gap = (term: string): Upskill => ({
  term,
  category: "tool",
  spellings: [term],
  merged: [],
  jobs: 3,
  nearMisses: 0,
  share: 0.3,
  requiredShare: 1,
  score: 3,
  poor: 0,
  trend: "steady",
  recent: 0,
  previous: 0,
  closeTo: [],
  examples: [],
  nearMissExamples: [],
  families: [],
  outsideField: false,
});
const empty: UpskillsReport = {
  windowDays: 60,
  version: "v-empty",
  families: [],
  jobsConsidered: 0,
  missing: [],
  quickWins: [],
  demand: [],
  coverage: cov(),
  byCategory: [],
  nextMoves: [],
  rescoreJobs: 0,
};
const full: UpskillsReport = {
  ...empty,
  version: "v7",
  jobsConsidered: 10,
  missing: [gap("Kafka")],
  demand: [row("Python", "covered"), row("Kafka", "missing")],
  coverage: cov({ covered: 8, missing: 3 }),
  byCategory: [{ category: "tool", ...cov({ covered: 8, missing: 3 }) }],
};
const filters = { days: 60, category: "all", near: false, show: ["covered", "quick_win", "missing"], family: null } as const;
const board = (report: UpskillsReport, summaryAuto: boolean) =>
  renderToStaticMarkup(createElement(UpskillsBoard, { report, initial: { ...filters, show: [...filters.show] }, summaryAuto }));

describe("the Upskills board", () => {
  it("says a new CV hasn't been searched yet when the report has no jobs", () => {
    expect(notSearchedYet(empty)).toBe(true);
    expect(notSearchedYet(full)).toBe(false);
    // Another kind of role has jobs: that's a filter, not an unsearched CV.
    expect(notSearchedYet({ ...empty, families: [{ family: "data", label: "Data", jobs: 4, nearMisses: 0 }] })).toBe(false);

    const html = board(empty, true);
    expect(text(html)).toContain("Your new CV hasn't been searched yet. Run a search and Upskills fills in from the jobs it finds.");
    expect(html).toContain('href="/jobs"');
    // Nothing to summarise, so the panel doesn't load even with the switch on.
    expect(html).not.toContain("data-ai-summary");
  });

  it("loads the summary panel only while the switch is on", () => {
    const off = board(full, false);
    expect(off).not.toContain("data-ai-summary");
    expect(off).toMatch(/role="switch" aria-checked="false" aria-label="AI summary"/);

    const on = board(full, true);
    expect(on).toContain('data-ai-summary="v7"');
    expect(on).toMatch(/role="switch" aria-checked="true" aria-label="AI summary"/);
  });
});

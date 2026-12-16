import { describe, expect, it, vi } from "vitest";
import {
  acceptAllOf,
  acceptedCount,
  applyImprove,
  hasLines,
  improveFlow,
  improveSkillKey,
  loadKeywords,
  tidiedSkills,
  toggled,
  type ImproveView,
  wordDiff,
} from "./cvImprove";
import { stagedSummary, unstage } from "./cvUpgrade";
import type { ImproveKeywords, ImproveProposal, MasterCV } from "./types";

// 15 Dec (M49): "Improve with Luna" — staging the accepted lines into the draft, taking them back out,
// and the dialog's steps.

const cv: MasterCV = {
  version: 4,
  person: { name: "Jordan Ellery", location: "London", links: [] },
  summary: { id: "sum-01", text: "Engineer who was responsible for building gateways.", generated: true },
  experience: [
    {
      id: "exp-1",
      title: "AI Intern",
      org: "ITU",
      start: "2026-02",
      end: "2026-08",
      bullets: [
        { id: "exp-1-01", text: "Was responsible for building a FastAPI gateway for prompts.", tags: ["python"] },
        { id: "exp-1-02", text: "Helped to write prompt templates with the security team.", tags: [] },
      ],
    },
  ],
  projects: [{ id: "prj-1", title: "Builder", org: "Fieldmark", start: "", end: "", bullets: [{ id: "prj-1-01", text: "Worked on shipping it.", tags: [] }] }],
  education: [],
  skills: [
    { name: "python", group: "Languages", level: "expert" },
    { name: "Python", aliases: ["py"], group: "Languages" },
    { name: "PostgreSQL", aliases: ["Postgres"], group: "Data" },
  ],
  languages: [],
};

const proposal: ImproveProposal = {
  summary: { before: cv.summary!.text, after: "Engineer building gateways.", keywords: [] },
  lines: [
    { id: "exp-1-01", roleId: "exp-1", before: "Was responsible for building a FastAPI gateway for prompts.", after: "Built a FastAPI gateway for prompts in Docker.", keywords: ["Docker"] },
    { id: "exp-1-02", roleId: "exp-1", before: "Helped to write prompt templates with the security team.", after: "Wrote prompt templates with the security team.", keywords: [] },
    { id: "prj-1-01", roleId: "prj-1", before: "Worked on shipping it.", after: "Shipped it.", keywords: [] },
  ],
  skills: { before: ["python", "Python", "PostgreSQL"], after: ["PostgreSQL", "Python", "Docker"], added: ["Docker"] },
  unused: ["Kubernetes"],
  model: "demo:openai/gpt-6-luna",
};

const bullet = (c: MasterCV, id: string) => [...c.experience, ...c.projects].flatMap((r) => r.bullets).find((b) => b.id === id)!;

describe("staging", () => {
  it("puts every accepted line, the summary and the tidied skills into the draft, ids and tags kept", () => {
    const { cv: next, change, skipped } = applyImprove(cv, proposal, acceptAllOf(proposal));
    expect(skipped).toBe(0);
    expect(bullet(next, "exp-1-01")).toEqual({ id: "exp-1-01", text: "Built a FastAPI gateway for prompts in Docker.", tags: ["python"] });
    expect(bullet(next, "prj-1-01").text).toBe("Shipped it.");
    expect(next.summary).toEqual({ id: "sum-01", text: "Engineer building gateways." }); // the person's own now
    // python and Python are one skill: the first's group and level, both spellings' aliases, cased as Luna wrote it.
    expect(next.skills).toEqual([
      { name: "PostgreSQL", aliases: ["Postgres"], group: "Data" },
      { name: "Python", group: "Languages", level: "expert", aliases: ["py"] },
      { name: "Docker" },
    ]);
    expect(change).toMatchObject({ kind: "improve", summary: { generated: true }, skills: { added: ["Docker"] } });
    expect(change!.lines.map((l) => l.id)).toEqual(["exp-1-01", "exp-1-02", "prj-1-01"]);
    expect(stagedSummary(change!)).toBe("Improved 4 lines · skills tidied (1 added)");
    expect(cv.experience[0].bullets[0].text).toMatch(/^Was responsible/); // the draft passed in is untouched
  });

  it("leaves out what was rejected", () => {
    const accept = { summary: false, skills: false, lines: { "exp-1-01": true, "exp-1-02": false, "prj-1-01": false } };
    const { cv: next, change } = applyImprove(cv, proposal, accept);
    expect(bullet(next, "exp-1-01").text).toMatch(/^Built/);
    expect(bullet(next, "exp-1-02").text).toMatch(/^Helped/);
    expect(next.summary).toEqual(cv.summary);
    expect(next.skills).toBe(cv.skills);
    expect(stagedSummary(change!)).toBe("Improved 1 line");
  });

  it("skips a line, the summary or the skills edited since Luna read them, and stages nothing when that is all", () => {
    const edited: MasterCV = {
      ...cv,
      summary: { id: "sum-01", text: "My own words." },
      experience: [{ ...cv.experience[0], bullets: [{ id: "exp-1-01", text: "Typed this myself.", tags: [] }] }],
      projects: [],
      skills: [{ name: "Go" }],
    };
    const { cv: next, change, skipped } = applyImprove(edited, proposal, acceptAllOf(proposal));
    expect(change).toBeNull();
    expect(next).toBe(edited);
    expect(skipped).toBe(5); // the summary, three lines (one edited, two gone) and the skills
  });

  it("takes an improvement back out, keeping anything edited since", () => {
    const { cv: staged, change } = applyImprove(cv, proposal, acceptAllOf(proposal));
    expect(unstage(staged, change!)).toEqual(cv);
    const later: MasterCV = {
      ...staged,
      experience: [{ ...staged.experience[0], bullets: [{ ...staged.experience[0].bullets[0], text: "Edited after staging." }, staged.experience[0].bullets[1]] }],
      skills: [...staged.skills, { name: "Rust" }],
    };
    const back = unstage(later, change!);
    expect(bullet(back, "exp-1-01").text).toBe("Edited after staging.");
    expect(bullet(back, "exp-1-02").text).toMatch(/^Helped/);
    expect(back.skills.map((s) => s.name)).toEqual(["PostgreSQL", "Python", "Rust"]); // only Docker, the one added, comes off
  });

  it("names a skills-only change", () => {
    const only: ImproveProposal = { ...proposal, summary: undefined, lines: [] };
    const { change } = applyImprove(cv, only, acceptAllOf(only));
    expect(stagedSummary(change!)).toBe("Skills list tidied (1 added)");
  });

  it("files an added skill beside its kind on a grouped CV, and keeps every skill the list left out", () => {
    const out = tidiedSkills([{ name: "Python", group: "Languages" }, { name: "Excel", group: "Tools" }], ["Python", "TypeScript"]);
    expect(out).toEqual([{ name: "Python", group: "Languages" }, { name: "TypeScript", group: "Languages" }, { name: "Excel", group: "Tools" }]);
    expect(improveSkillKey("Next JS")).toBe(improveSkillKey("next.js"));
  });

  it("knows a CV with nothing to improve", () => {
    expect(hasLines(cv)).toBe(true);
    expect(hasLines({ ...cv, summary: undefined, experience: [], projects: [] })).toBe(false);
  });
});

describe("the dialog's steps", () => {
  const words: ImproveKeywords = {
    jobs: 12,
    backed: [{ term: "Docker", jobs: 6, where: "Shipped it in Docker.", status: "quick_win" }],
    gaps: [{ term: "Kubernetes", jobs: 7 }],
  };

  it("loads the keywords with every backed one kept and no gap ticked, or says it couldn't", async () => {
    const seen: ImproveView[] = [];
    await loadKeywords({ keywords: async () => words, improve: vi.fn() }, (v) => seen.push(v));
    expect(seen).toEqual([{ step: "loading" }, { step: "keywords", words, ticked: [], skip: [] }]);
    const failed: ImproveView[] = [];
    await loadKeywords({ keywords: () => Promise.reject(new Error("Agent down.")), improve: vi.fn() }, (v) => failed.push(v));
    expect(failed.at(-1)).toEqual({ step: "unavailable", message: "Agent down." });
  });

  it("sends only the ticked gaps and the unticked backed terms, and reviews with everything accepted", async () => {
    const improve = vi.fn(async () => proposal);
    const seen: ImproveView[] = [];
    await improveFlow({ words, ticked: ["Kubernetes"], skip: ["Docker"] }, { keywords: vi.fn(), improve }, (v) => seen.push(v));
    expect(improve).toHaveBeenCalledWith({ gaps: ["Kubernetes"], skip: ["Docker"] });
    expect(seen.map((v) => v.step)).toEqual(["working", "review"]);
    const review = seen[1] as Extract<ImproveView, { step: "review" }>;
    expect(acceptedCount(proposal, review.accept)).toBe(5);
    expect(acceptedCount(proposal, { ...review.accept, skills: false, lines: { ...review.accept.lines, "prj-1-01": false } })).toBe(3);
  });

  it("fails to the failed step with the choices kept", async () => {
    const seen: ImproveView[] = [];
    await improveFlow({ words, ticked: [], skip: [] }, { keywords: vi.fn(), improve: () => Promise.reject(new Error("This week's model budget is spent.")) }, (v) => seen.push(v));
    expect(seen.at(-1)).toEqual({ step: "failed", words, ticked: [], skip: [], message: "This week's model budget is spent." });
  });

  it("ticks and unticks", () => {
    expect(toggled(["A"], "B", true)).toEqual(["A", "B"]);
    expect(toggled(["A", "B"], "A", false)).toEqual(["B"]);
    expect(toggled(["A"], "A", true)).toEqual(["A"]);
  });

  it("marks the words Luna cut and the words she wrote", () => {
    const d = wordDiff("Was responsible for building a gateway.", "Built a gateway in Docker.");
    expect(d.before.filter((p) => p.changed).map((p) => p.text)).toEqual(["Was", "responsible", "for", "building"]);
    expect(d.after.filter((p) => p.changed).map((p) => p.text)).toEqual(["Built", "in", "Docker."]);
    expect(d.after.map((p) => p.text).join(" ")).toBe("Built a gateway in Docker.");
  });
});

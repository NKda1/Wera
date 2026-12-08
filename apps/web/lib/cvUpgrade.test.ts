import { describe, expect, it, vi } from "vitest";
import {
  applyProposal,
  blankForm,
  formProblems,
  nextBulletId,
  nextRoleId,
  quickCheck,
  stagedFrom,
  stagedSummary,
  unstage,
  upgradeBody,
  upgradeFlow,
  type UpgradeForm,
  type UpgradeView,
  withLines,
  withProject,
  withRole,
} from "./cvUpgrade";
import type { MasterCV, UpgradeProposal } from "./types";

const cv: MasterCV = {
  version: 4,
  person: { name: "Jordan Ellery", location: "London", links: [] },
  experience: [
    { id: "exp-1", title: "AI Intern", org: "ITU", start: "2026-02", end: "2026-08", bullets: [{ id: "exp-1-01", text: "Built a FastAPI gateway.", tags: [] }] },
    { id: "exp-2", title: "Tutor", org: "Westmoor", start: "2024", end: "2025", bullets: [] },
  ],
  projects: [{ id: "prj-1", title: "Builder", org: "Fieldmark", start: "", end: "", bullets: [{ id: "prj-1-01", text: "Shipped it.", tags: [] }] }],
  education: [],
  skills: [{ name: "Python", group: "Languages" }, { name: "PostgreSQL", aliases: ["Postgres"], group: "Data" }],
  languages: [],
};
const flat: MasterCV = { ...cv, skills: [{ name: "Python" }] };

describe("ids and places", () => {
  it("gives a new role the next free id and puts it where its start date falls", () => {
    const { cv: next, roleId } = withRole(cv, { title: "Analyst", org: "Acme", location: " Leeds ", start: "2025-03", end: "2025-12" }, ["Cut the close from 5 days to 3.", " "]);
    expect(roleId).toBe("exp-3");
    expect(next.experience.map((r) => r.id)).toEqual(["exp-1", "exp-3", "exp-2"]); // after 2026-02, before 2024
    expect(next.experience[1]).toEqual({
      id: "exp-3",
      title: "Analyst",
      org: "Acme",
      location: "Leeds",
      start: "2025-03",
      end: "2025-12",
      bullets: [{ id: "exp-3-01", text: "Cut the close from 5 days to 3.", tags: [] }],
    });
    expect(cv.experience).toHaveLength(2); // the CV it was given is untouched
  });

  it("puts the newest role first and an undated project last", () => {
    expect(withRole(cv, { title: "Lead", org: "Acme", start: "2026-05", end: "present" }, []).cv.experience[0].id).toBe("exp-3");
    const { cv: next, roleId } = withProject(cv, { title: "Maker", org: "Rota planner", start: "", end: "" }, ["Built a rota planner in Python for 40 volunteers."]);
    expect(roleId).toBe("prj-2");
    expect(next.projects.map((r) => r.id)).toEqual(["prj-1", "prj-2"]);
    expect(next.projects[1].bullets[0].id).toBe("prj-2-01");
  });

  it("skips an id another list has taken", () => {
    const taken = { ...cv, projects: [...cv.projects, { ...cv.projects[0], id: "prj-2" }], experience: [...cv.experience, { ...cv.experience[1], id: "exp-3" }] };
    expect(nextRoleId(taken, "experience")).toBe("exp-4");
    expect(nextRoleId(taken, "projects")).toBe("prj-3");
    expect(nextBulletId(cv.experience[0])).toBe("exp-1-02");
  });

  it("adds lines to a role or a project, each with the next id, and nothing for a gone role", () => {
    const next = withLines(cv, "exp-1", ["Led the rollout.", "", "Cut latency by 40%."]);
    expect(next.experience[0].bullets.map((b) => [b.id, b.text])).toEqual([
      ["exp-1-01", "Built a FastAPI gateway."],
      ["exp-1-02", "Led the rollout."],
      ["exp-1-03", "Cut latency by 40%."],
    ]);
    expect(withLines(cv, "prj-1", ["Wrote the docs."]).projects[0].bullets[1].id).toBe("prj-1-02");
    expect(withLines(cv, "exp-gone", ["Led it."])).toBe(cv);
    expect(withLines(cv, "exp-1", ["  "])).toBe(cv);
  });
});

describe("staging", () => {
  it("adds lines and skills into their groups, and says what it added", () => {
    const { cv: next, change } = applyProposal(cv, {
      kind: "add_to_role",
      roleId: "exp-1",
      bullets: ["Cut redaction misses from 12 to 2 a week with Presidio.", "Ran evals on Redis-cached prompts."],
      skills: [{ name: "Redis", group: "Data" }, { name: "Presidio", group: "Other skills" }, { name: "postgres" }, { name: "Kafka" }],
    });
    expect(change).toEqual({ kind: "add_to_role", roleId: "exp-1", label: "AI Intern, ITU", created: false, bulletIds: ["exp-1-02", "exp-1-03"], skills: ["Redis", "Presidio", "Kafka"] });
    expect(next.skills).toEqual([
      { name: "Python", group: "Languages" },
      { name: "PostgreSQL", aliases: ["Postgres"], group: "Data" },
      { name: "Redis", group: "Data" },
      { name: "Presidio" }, // "Other skills" is no group
      { name: "Kafka", group: "Data" }, // no group given: beside its kind
    ]);
    expect(stagedSummary(change)).toBe("2 new lines under AI Intern, ITU · 3 skills");
  });

  it("adds a skill once however often it is staged, and none to a flat list's groups", () => {
    const once = applyProposal(flat, { kind: "add_to_project", roleId: "prj-1", bullets: ["Shipped v2 with Redis."], skills: [{ name: "Redis" }] });
    const twice = applyProposal(once.cv, { kind: "add_to_project", roleId: "prj-1", bullets: [], skills: [{ name: "redis" }] });
    expect(twice.cv.skills).toEqual([{ name: "Python" }, { name: "Redis" }]);
    expect(twice.change.skills).toEqual([]);
    expect(stagedSummary(once.change)).toBe("1 new line under Builder, Fieldmark · 1 skill");
  });

  it("creates a new role or project, and takes any staging back out", () => {
    const role = applyProposal(cv, { kind: "new_role", entry: { title: "Analyst", org: "Acme", start: "2025-03", end: "present" }, bullets: ["Built the model.", "Cut the close by 2 days."], skills: [{ name: "Excel" }] });
    expect(role.change).toMatchObject({ roleId: "exp-3", created: true, bulletIds: ["exp-3-01", "exp-3-02"], skills: ["Excel"] });
    expect(stagedSummary(role.change)).toBe("New role: Analyst, Acme with 2 lines · 1 skill");
    expect(unstage(role.cv, role.change)).toEqual(cv);

    const project = applyProposal(cv, { kind: "new_project", entry: { title: "Maker", org: "Rota planner", start: "", end: "" }, bullets: ["Built it."], skills: [] });
    expect(stagedSummary(project.change)).toBe("New project: Maker, Rota planner with 1 line");

    const added = applyProposal(cv, { kind: "add_to_role", roleId: "exp-1", bullets: ["Led the rollout."], skills: [{ name: "Redis" }] });
    expect(unstage(added.cv, added.change)).toEqual(cv);
  });
});

describe("the form", () => {
  it("starts an add on the first role or project, and a new role on present", () => {
    expect(blankForm("add_to_role", cv).roleId).toBe("exp-1");
    expect(blankForm("add_to_project", cv).roleId).toBe("prj-1");
    expect(blankForm("new_role", cv)).toMatchObject({ roleId: "", end: "present" });
    expect(blankForm("new_project", cv).end).toBe("");
  });

  it("asks for what the agent would refuse", () => {
    const text = "x".repeat(40);
    expect(formProblems({ ...blankForm("add_to_role", cv), text: "too short" })).toEqual({ text: expect.stringMatching(/at least 40/) });
    expect(formProblems({ ...blankForm("new_role", cv), text, end: "" })).toEqual({ title: "Add a title", org: "Add an organisation", start: "Add when it started", end: expect.any(String) });
    expect(formProblems({ ...blankForm("new_project", cv), text, title: "Maker", org: "Rota" })).toEqual({});
    expect(formProblems({ ...blankForm("new_role", cv), text, title: "A", org: "B", start: "2025-06", end: "2024" }).end).toMatch(/before it starts/);
    expect(formProblems({ ...blankForm("new_role", cv), text, title: "A", org: "B", start: "2025", end: "2025-03" })).toEqual({});
  });

  it("sends only what the kind needs", () => {
    const form: UpgradeForm = { kind: "add_to_role", roleId: "exp-1", title: "x", org: "y", location: "", start: "", end: "", text: "  Paragraph.  " };
    expect(upgradeBody(form)).toEqual({ kind: "add_to_role", roleId: "exp-1", text: "Paragraph." });
    expect(upgradeBody({ ...form, kind: "new_role", title: " Analyst ", org: "Acme", start: "2025", end: "present" })).toEqual({
      kind: "new_role",
      text: "Paragraph.",
      title: "Analyst",
      org: "Acme",
      start: "2025",
      end: "present",
    });
  });
});

describe("the dialog's steps", () => {
  const form: UpgradeForm = { ...blankForm("add_to_role", cv), text: "I cut the redaction misses with Presidio and Redis, from 12 to 2 a week." };
  const proposal: UpgradeProposal = {
    kind: "add_to_role",
    roleId: "exp-1",
    bullets: ["Cut redaction misses from 12 to 2 a week with Presidio."],
    skills: [{ name: "Presidio", group: "Privacy" }, { name: "Redis" }],
    model: "openai/gpt-6-luna",
  };

  it("goes write → writing → review, every skill ticked and placed", async () => {
    const seen: UpgradeView[] = [];
    const upgrade = vi.fn(async () => proposal);
    await upgradeFlow(form, cv, { upgrade }, (v) => seen.push(v));
    expect(upgrade).toHaveBeenCalledWith({ kind: "add_to_role", roleId: "exp-1", text: form.text });
    expect(seen.map((v) => v.step)).toEqual(["writing", "review"]);
    const review = seen[1] as Extract<UpgradeView, { step: "review" }>;
    expect(review.skills).toEqual([
      { name: "Presidio", group: "Privacy", keep: true },
      { name: "Redis", group: "Data", keep: true }, // beside PostgreSQL
    ]);
    const edited = { ...review, bullets: [...review.bullets, "  "], skills: [review.skills[0], { ...review.skills[1], keep: false }] };
    expect(stagedFrom(edited)).toEqual({ kind: "add_to_role", roleId: "exp-1", bullets: proposal.bullets, skills: [{ name: "Presidio", group: "Privacy" }] });
  });

  it("fails to the failed step, and Try again runs it once more", async () => {
    const seen: UpgradeView[] = [];
    const upgrade = vi.fn().mockRejectedValueOnce(new Error("This week's model budget is spent.")).mockResolvedValueOnce(proposal);
    await upgradeFlow(form, cv, { upgrade }, (v) => seen.push(v));
    expect(seen.at(-1)).toEqual({ step: "failed", form, message: "This week's model budget is spent." });
    await upgradeFlow(form, cv, { upgrade }, (v) => seen.push(v));
    expect(seen.map((v) => v.step)).toEqual(["writing", "failed", "writing", "review"]);
  });

  it("goes back to the form with the fields a refusal names", async () => {
    const seen: UpgradeView[] = [];
    const refused = Object.assign(new Error("That role isn't on your CV any more."), { fields: { roleId: "Pick a role on your CV" } });
    await upgradeFlow(form, cv, { upgrade: async () => Promise.reject(refused) }, (v) => seen.push(v));
    expect(seen.at(-1)).toEqual({ step: "write", form, errors: { roleId: "Pick a role on your CV" } });
  });

  it("checks a line's length and figure while it is edited, and says nothing when there's nothing to say", () => {
    expect(quickCheck("Cut redaction misses from 12 to 2 a week with Presidio.")).toBeUndefined();
    expect(quickCheck("Led the rollout of the new gateway to every team.")).toEqual({ issues: ["no_number"], suggestions: [], words: 10 });
    expect(quickCheck("word ".repeat(33))?.issues).toEqual(["too_long", "no_number"]);
    expect(quickCheck("  ")).toBeUndefined();
  });
});

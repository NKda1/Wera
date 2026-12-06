import { describe, expect, it } from "vitest";
import type { Contact, CvInsights, MasterCV, Skill } from "@/lib/types";
import {
  carryNote,
  checkNotes,
  cleanAliases,
  cvSkillGroups,
  digest,
  dirtySections,
  fieldId,
  groupSkills,
  hasSkill,
  hasSkillGroups,
  issueLabel,
  moveSkill,
  neighbour,
  openSuggestions,
  savedText,
  sectionOf,
  skillsChanged,
  skillsCount,
  valueAt,
} from "./editor";

const cv: MasterCV = {
  version: 4,
  person: { name: "Jordan Ellery", location: "London", links: [{ label: "Code", url: "https://code.example" }] },
  summary: { id: "sum-01", text: "Graduate building production AI tooling for real users." },
  experience: [
    {
      id: "exp-a",
      title: "AI Intern",
      org: "IDSU",
      start: "2025-06",
      end: "present",
      bullets: [
        { id: "exp-a-01", text: "Built a FastAPI gateway.", tags: [] },
        { id: "exp-a-02", text: "Responsible for prompts.", tags: [] },
      ],
    },
  ],
  projects: [],
  education: [{ id: "edu-01", degree: "BSc Computer Science", institution: "UCL" }],
  skills: [{ name: "Python" }, { name: "PostgreSQL", aliases: ["Postgres"] }, { name: "Excel" }, { name: "Docker" }],
  languages: [{ name: "English", level: "Native" }],
};
const contact: Contact = { email: "j@example.com", phone: "+44 7700 900123" };
const copy = (): MasterCV => structuredClone(cv);

describe("digests", () => {
  it("says each section's gist on one line", () => {
    expect(digest("contact", cv, contact)).toBe("Jordan Ellery · London · 1 link · email and phone saved privately");
    expect(digest("summary", cv, contact)).toBe("8 words · Graduate building production AI tooling for real users.");
    expect(digest("experience", cv, contact)).toBe("1 role · 2 lines · newest: AI Intern, IDSU");
    expect(digest("projects", cv, contact)).toBe("No projects yet");
    expect(digest("education", cv, contact)).toBe("BSc Computer Science, UCL");
    expect(digest("skills", cv, contact)).toBe("4 skills · 1 language");
    expect(digest("import", cv, contact)).toMatch(/^Version 4/);
  });

  it("clips a long summary and says when there is none", () => {
    const long = { ...copy(), summary: { id: "sum-01", text: "word ".repeat(40).trim() } };
    expect(digest("summary", long, contact).endsWith("…")).toBe(true);
    expect(digest("summary", { ...copy(), summary: undefined }, contact)).toBe("No summary");
    expect(digest("contact", cv, { email: "" })).toContain("no email or phone yet");
  });
});

describe("unsaved marks", () => {
  it("marks only the sections whose part changed", () => {
    const d = copy();
    d.experience[0].bullets[0].text = "Built a FastAPI gateway for 3 teams.";
    d.languages.push({ name: "French", level: "Fluent" });
    expect([...dirtySections(d, cv, contact, contact)].sort()).toEqual(["experience", "skills"]);
    expect([...dirtySections(cv, cv, { ...contact, phone: "" }, contact)]).toEqual(["contact"]);
    expect(dirtySections(cv, cv, contact, contact).size).toBe(0);
  });

  it("maps a field path to its section and its input", () => {
    expect(sectionOf("experience.0.title")).toBe("experience");
    expect(sectionOf("person.name")).toBe("contact");
    expect(sectionOf("languages.0.name")).toBe("skills");
    expect(fieldId("experience.0.title")).toBe("f-experience-0-title");
    expect(issueLabel({ message: "Add a title", where: "experience.0.title" })).toBe("Experience, role 1: Add a title");
    expect(issueLabel({ message: "RenderCV couldn't typeset it" })).toBe("RenderCV couldn't typeset it");
  });

  it("knows a line still as saved", () => {
    expect(savedText(cv, "exp-a-01")).toBe("Built a FastAPI gateway.");
    expect(savedText(cv, "sum-01")).toBe(cv.summary!.text);
    expect(savedText(cv, "exp-a-09")).toBeUndefined();
  });
});

describe("line checks", () => {
  it("says what to change, weakest first", () => {
    const notes = checkNotes({ issues: ["weak_verb", "no_number", "too_short"], words: 3, weakPhrase: "Responsible for", suggestions: ["Led", "Owned", "Managed", "Ran"] });
    expect(notes.map((n) => n.text)).toEqual([
      "Opens weakly with “Responsible for”. Try Led, Owned, Managed",
      "No figure yet: how many, how much, how fast?",
      "3 words: say what changed because of it.",
    ]);
    expect(checkNotes({ issues: ["no_number"], words: 12, suggestions: [], figurePrompt: "cut onboarding time" })[0].text).toContain("“cut onboarding time”");
    expect(checkNotes({ issues: [], words: 12, suggestions: [] })).toEqual([]);
  });

  it("names the keywords a line carries", () => {
    expect(carryNote(5, ["FastAPI", "PII"])).toBe("Carries keywords 5 recent jobs ask for: FastAPI, PII");
    expect(carryNote(1, [])).toBe("Carries keywords 1 recent job ask for");
    expect(carryNote(0, ["x"])).toBeNull();
  });
});

describe("skill chips", () => {
  const insights: Pick<CvInsights, "skills" | "suggestions"> = {
    skills: [
      { name: "Python", jobs: 16, category: "hard_skill" },
      { name: "PostgreSQL", jobs: 11, category: "tool" },
      { name: "Excel", jobs: 0 },
      { name: "Docker", jobs: 4, category: "tool" },
    ],
    suggestions: [
      { term: "Azure", jobs: 5, line: "Hosted on Azure AI Foundry" },
      { term: "postgres", jobs: 3, line: "Supabase / Postgres" },
    ],
  };

  it("groups by the kind the posts give a skill, in the CV's order", () => {
    const groups = groupSkills([...cv.skills, { name: "Azure" }], insights);
    expect(groups.map((g) => [g.id, g.items.map((x) => x.skill.name)])).toEqual([
      ["hard_skill", ["Python"]],
      ["tool", ["PostgreSQL", "Docker"]],
      ["new", ["Azure"]],
      ["other", ["Excel"]],
    ]);
    // A suggestion added since the save says its jobs; the list keeps the CV's indices.
    expect(groups.find((g) => g.id === "new")!.items[0]).toMatchObject({ index: 4, jobs: 5 });
  });

  it("shows a CV's own groups in the order it uses them, ungrouped skills last (6 Dec)", () => {
    const skills: Skill[] = [
      { name: "Python", group: "Languages" },
      { name: "Excel" },
      { name: "PostgreSQL", group: "Data" },
      { name: "Docker", group: "Other skills" },
      { name: "SQL", group: "Languages" },
    ];
    expect(hasSkillGroups(skills)).toBe(true);
    expect(hasSkillGroups(cv.skills)).toBe(false);
    const groups = cvSkillGroups(skills, insights);
    expect(groups.map((g) => [g.label, g.group, g.items.map((x) => x.skill.name)])).toEqual([
      ["Languages", "Languages", ["Python", "SQL"]],
      ["Data", "Data", ["PostgreSQL"]],
      ["Other skills", null, ["Excel", "Docker"]],
    ]);
    expect(groups[0].items.map((x) => [x.index, x.jobs])).toEqual([
      [0, 16],
      [4, null],
    ]);
  });

  it("is one plain list until the insights arrive", () => {
    const groups = groupSkills(cv.skills, null);
    expect(groups).toHaveLength(1);
    expect(groups[0].items.map((x) => x.jobs)).toEqual([null, null, null, null]);
  });

  it("moves a skill to where it was dropped, and nowhere else", () => {
    const names = (s: Skill[]) => s.map((x) => x.name);
    expect(names(moveSkill(cv.skills, 3, 1))).toEqual(["Python", "Docker", "PostgreSQL", "Excel"]);
    expect(names(moveSkill(cv.skills, 0, 2))).toEqual(["PostgreSQL", "Excel", "Python", "Docker"]);
    expect(moveSkill(cv.skills, 1, 1)).toBe(cv.skills);
    expect(moveSkill(cv.skills, 1, 9)).toBe(cv.skills);
    expect(moveSkill(cv.skills, 0, 2)).toHaveLength(cv.skills.length); // a move never drops one
  });

  it("finds the neighbour within the group for Move earlier and later", () => {
    const tools = [{ index: 1 }, { index: 3 }];
    expect(neighbour(tools, 3, -1)).toBe(1);
    expect(neighbour(tools, 3, 1)).toBeNull();
    expect(neighbour(tools, 2, 1)).toBeNull();
  });

  it("keeps aliases clean", () => {
    expect(cleanAliases("PostgreSQL", [" Postgres ", "postgresql", "", "postgres", "PG"])).toEqual(["Postgres", "PG"]);
  });

  it("suggests only what the draft doesn't name, under a name or an alias", () => {
    expect(hasSkill(cv.skills, "postgres")).toBe(true);
    expect(openSuggestions(cv.skills, insights.suggestions).map((s) => s.term)).toEqual(["Azure"]);
    expect(openSuggestions([...cv.skills, { name: "azure" }], insights.suggestions)).toEqual([]);
  });

  it("shows the list against the 15 a tailored CV lists", () => {
    expect(skillsCount(cv.skills, 15)).toMatchObject({ count: 4, over: false, text: "4 of up to 15 a tailored CV lists." });
    const many = Array.from({ length: 18 }, (_, i) => ({ name: `S${i}` }));
    expect(skillsCount([...many, { name: " " }], 15)).toMatchObject({ count: 18, over: true });
  });

  it("knows when the skills changed, which re-scores the shortlist once saved", () => {
    const d = copy();
    expect(skillsChanged(d, cv)).toBe(false);
    d.skills.push({ name: "Azure" });
    expect(skillsChanged(d, cv)).toBe(true);
  });
});

describe("error paths", () => {
  // 4 Dec: the editor hides a refused field's error once its value differs from the refused CV's.
  const cv = { projects: [{ start: "" }, { start: "2026-11" }] } as unknown as MasterCV;
  it("reads the value an error path points at", () => {
    expect(valueAt(cv, "projects.1.start")).toBe("2026-11");
    expect(valueAt(cv, "projects.0.start")).toBe("");
  });
  it("is undefined for a path the CV doesn't have", () => {
    expect(valueAt(cv, "projects.5.start")).toBeUndefined();
    expect(valueAt(cv, "email")).toBeUndefined();
    expect(valueAt(null, "projects.0.start")).toBeUndefined();
  });
});

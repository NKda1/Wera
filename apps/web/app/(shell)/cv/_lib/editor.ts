// The Master CV editor's arithmetic (CV-10…12, 23 Nov), kept out of the components so it is tested
// on its own: the sections and their one-line digests, what is unsaved where, how a line's checks
// read, and the skills list's grouping, order and suggestions.

import { OTHER_SKILLS } from "@/lib/skillGroups";
import type { Contact, CvInsights, CvIssue, CvLineCheck, CvSkillSuggestion, KeywordCategory, MasterCV, Skill } from "@/lib/types";

export type SectionId = "contact" | "summary" | "experience" | "projects" | "education" | "skills" | "import";

export const SECTIONS: { id: SectionId; label: string }[] = [
  { id: "contact", label: "Contact" },
  { id: "summary", label: "Summary" },
  { id: "experience", label: "Experience" },
  { id: "projects", label: "Projects" },
  { id: "education", label: "Education" },
  { id: "skills", label: "Skills" },
  { id: "import", label: "Import" },
];

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const words = (text: string) => text.trim().split(/\s+/).filter(Boolean).length;
const clip = (text: string, n: number) => (text.length > n ? `${text.slice(0, n - 1).trimEnd()}…` : text);

/** What a collapsed section says about itself, on one line. */
export function digest(id: SectionId, cv: MasterCV, contact: Contact): string {
  switch (id) {
    case "contact": {
      const parts = [cv.person.name || "No name yet", cv.person.location, plural(cv.person.links.length, "link")];
      const reach = [contact.email && "email", contact.phone && "phone"].filter(Boolean);
      parts.push(reach.length ? `${reach.join(" and ")} saved privately` : "no email or phone yet");
      return parts.filter(Boolean).join(" · ");
    }
    case "summary":
      return cv.summary?.text.trim() ? `${plural(words(cv.summary.text), "word")} · ${clip(cv.summary.text.trim(), 80)}` : "No summary";
    case "experience":
    case "projects": {
      const roles = cv[id];
      if (!roles.length) return id === "experience" ? "No roles yet" : "No projects yet";
      const lines = roles.reduce((n, r) => n + r.bullets.length, 0);
      const first = roles[0];
      const lead = [first.title, first.org].filter(Boolean).join(", ");
      return `${plural(roles.length, id === "experience" ? "role" : "project")} · ${plural(lines, "line")}${lead ? ` · ${id === "experience" ? "newest" : "first"}: ${lead}` : ""}`;
    }
    case "education":
      if (!cv.education.length) return "No education yet";
      return cv.education.length === 1
        ? [cv.education[0].degree, cv.education[0].institution].filter(Boolean).join(", ") || "1 entry"
        : `${plural(cv.education.length, "entry", "entries")} · ${cv.education[0].degree || cv.education[0].institution}`;
    case "skills":
      return `${plural(cv.skills.filter((s) => s.name.trim()).length, "skill")} · ${plural(cv.languages.length, "language")}`;
    case "import":
      return `Version ${cv.version} · import a new CV or export this one`;
  }
}

/** Which parts of the CV each section edits, for "unsaved" marks. */
function slice(id: SectionId, cv: MasterCV, contact: Contact): unknown {
  switch (id) {
    case "contact":
      return [cv.person, contact];
    case "summary":
      return cv.summary ?? null;
    case "experience":
    case "projects":
    case "education":
      return cv[id];
    case "skills":
      return [cv.skills, cv.languages];
    case "import":
      return null;
  }
}

/** The sections with unsaved changes. */
export function dirtySections(cv: MasterCV, saved: MasterCV, contact: Contact, savedContact: Contact): Set<SectionId> {
  return new Set(SECTIONS.map((s) => s.id).filter((id) => JSON.stringify(slice(id, cv, contact)) !== JSON.stringify(slice(id, saved, savedContact))));
}

/** The section a field path belongs to ("experience.0.title", "person.name", "skills.3.name"). */
export function sectionOf(path: string): SectionId {
  const head = path.split(".")[0];
  if (head === "person") return "contact";
  if (head === "languages") return "skills";
  return (SECTIONS.find((s) => s.id === head)?.id ?? "import") as SectionId;
}

/** The input a field path names: every validated field's id is `f-` and its path, dashed. */
export const fieldId = (path: string) => `f-${path.replace(/\./g, "-")}`;

/** A preview issue as the person reads it: "Experience, role 1: Add a title". */
export function issueLabel(issue: CvIssue): string {
  if (!issue.where) return issue.message;
  const [head, index] = issue.where.split(".");
  const n = Number(index) + 1;
  const where =
    head === "experience"
      ? `Experience, role ${n}`
      : head === "projects"
        ? `Projects, project ${n}`
        : head === "education"
          ? `Education, entry ${n}`
          : head === "person"
            ? "Contact"
            : head === "summary"
              ? "Summary"
              : head === "skills"
                ? `Skills, skill ${n}`
                : issue.where;
  return `${where}: ${issue.message}`;
}

/** What a line's checks say, in the order a rewrite would take them. */
export function checkNotes(check: CvLineCheck): { tone: "amber" | "neutral"; text: string }[] {
  const out: { tone: "amber" | "neutral"; text: string }[] = [];
  if (check.issues.includes("weak_verb")) {
    const verbs = check.suggestions.slice(0, 3).join(", ");
    out.push({ tone: "amber", text: `Opens weakly with “${check.weakPhrase ?? "a weak phrase"}”${verbs ? `. Try ${verbs}` : ""}` });
  } else if (check.issues.includes("no_verb")) {
    out.push({ tone: "amber", text: "Open with what you did: Built, Led, Cut…" });
  }
  if (check.issues.includes("no_number")) {
    out.push({ tone: "neutral", text: check.figurePrompt ? `No figure yet: how much, or how many? “${check.figurePrompt}”` : "No figure yet: how many, how much, how fast?" });
  }
  if (check.issues.includes("too_long")) out.push({ tone: "amber", text: `${check.words} words: past two printed lines. Keep it to the result.` });
  if (check.issues.includes("too_short")) out.push({ tone: "neutral", text: `${plural(check.words, "word")}: say what changed because of it.` });
  return out;
}

/** "Carries keywords 5 recent jobs ask for: FastAPI, PII", or null when it carries none. */
export function carryNote(jobs: number, terms: string[]): string | null {
  if (!jobs) return null;
  return `Carries keywords ${plural(jobs, "recent job")} ask for${terms.length ? `: ${terms.join(", ")}` : ""}`;
}

// ---- skills ----

export const SKILL_GROUPS: { id: KeywordCategory | "new" | "other"; label: string }[] = [
  { id: "hard_skill", label: "Skills" },
  { id: "tool", label: "Tools" },
  { id: "methodology", label: "Methods" },
  { id: "qualification", label: "Qualifications" },
  { id: "new", label: "Added, not saved yet" },
  { id: "other", label: "Not asked for recently" },
];
export type SkillGroupId = (typeof SKILL_GROUPS)[number]["id"];

const key = (s: string) => s.trim().toLowerCase();
const names = (s: Pick<Skill, "name" | "aliases">) => [s.name, ...(s.aliases ?? [])].map(key).filter(Boolean);

/** Each skill's place on the board: its index in the CV's list, and the group the posts put it in
 *  (`CvSkillInsight.category`). A skill the insights don't know is new since the save; one no
 *  recent job asks for is "Not asked for recently". Groups in `SKILL_GROUPS` order, each in the
 *  CV's own order, empty groups left out. */
export function groupSkills(
  skills: Skill[],
  insights: Pick<CvInsights, "skills" | "suggestions"> | null | undefined,
): { id: SkillGroupId; label: string; items: { skill: Skill; index: number; jobs: number | null }[] }[] {
  const known = new Map((insights?.skills ?? []).map((s) => [key(s.name), s]));
  const suggested = new Map((insights?.suggestions ?? []).map((s) => [key(s.term), s]));
  const grouped = new Map<SkillGroupId, { skill: Skill; index: number; jobs: number | null }[]>();
  skills.forEach((skill, index) => {
    const seen = known.get(key(skill.name));
    const tip = suggested.get(key(skill.name));
    // Without insights there is nothing to group by: one list, the CV's order.
    const group: SkillGroupId = !insights ? "hard_skill" : seen ? (seen.jobs ? (seen.category ?? "hard_skill") : "other") : "new";
    const jobs = seen ? seen.jobs : (tip?.jobs ?? null);
    grouped.set(group, [...(grouped.get(group) ?? []), { skill, index, jobs }]);
  });
  return SKILL_GROUPS.filter((g) => grouped.has(g.id)).map((g) => ({ ...g, items: grouped.get(g.id)! }));
}

/** 6 Dec: whether the CV lays its skills out in its own groups ("Languages", "AI & agents"). */
export const hasSkillGroups = (skills: Skill[]) => skills.some((s) => s.group?.trim());

/** 6 Dec: the skills under the CV's own group headers, groups in the order the CV first uses them
 *  and each in the CV's order, with "Other skills" (no group, or one called that) last. `jobs` as
 *  `groupSkills` counts them, so a chip says how many recent jobs ask for it either way. */
export function cvSkillGroups(
  skills: Skill[],
  insights: Pick<CvInsights, "skills" | "suggestions"> | null | undefined,
): { id: string; label: string; group: string | null; items: { skill: Skill; index: number; jobs: number | null }[] }[] {
  const known = new Map((insights?.skills ?? []).map((s) => [key(s.name), s]));
  const suggested = new Map((insights?.suggestions ?? []).map((s) => [key(s.term), s]));
  const grouped = new Map<string, { label: string; group: string | null; items: { skill: Skill; index: number; jobs: number | null }[] }>();
  skills.forEach((skill, index) => {
    const label = skill.group?.trim() || OTHER_SKILLS;
    const id = key(label);
    const jobs = known.get(key(skill.name))?.jobs ?? suggested.get(key(skill.name))?.jobs ?? null;
    const at = grouped.get(id) ?? { label, group: id === key(OTHER_SKILLS) ? null : label, items: [] };
    at.items.push({ skill, index, jobs });
    grouped.set(id, at);
  });
  const other = key(OTHER_SKILLS);
  return [...grouped].sort(([a], [b]) => Number(a === other) - Number(b === other)).map(([id, g]) => ({ id, ...g }));
}

/** The list with the skill at `from` moved to where `to` is (before it when moving up, after it
 *  when moving down), as a drop on a chip or "Move earlier / later" does. */
export function moveSkill(skills: Skill[], from: number, to: number): Skill[] {
  if (from === to || from < 0 || to < 0 || from >= skills.length || to >= skills.length) return skills;
  const next = [...skills];
  const [moved] = next.splice(from, 1);
  next.splice(to, 0, moved);
  return next;
}

/** The neighbour in the same group, for "Move earlier / later": the list's index to move to. */
export function neighbour(group: { index: number }[], index: number, step: -1 | 1): number | null {
  const at = group.findIndex((x) => x.index === index);
  const other = group[at + step];
  return at >= 0 && other ? other.index : null;
}

/** Aliases as the chip editor holds them: trimmed, no blanks, none repeating the name or another. */
export function cleanAliases(name: string, aliases: string[]): string[] {
  const seen = new Set([key(name)]);
  return aliases
    .map((a) => a.trim())
    .filter((a) => {
      if (!a || seen.has(key(a))) return false;
      seen.add(key(a));
      return true;
    });
}

/** Whether the list already names `term`, under a name or an alias. */
export const hasSkill = (skills: Skill[], term: string) => skills.some((s) => names(s).includes(key(term)));

/** Upskills' quick wins the draft doesn't name yet, most-asked first (the agent's order). */
export function openSuggestions(skills: Skill[], suggestions: CvSkillSuggestion[]): CvSkillSuggestion[] {
  return suggestions.filter((s) => !hasSkill(skills, s.term));
}

/** "13 / 15": the list against what a tailored CV lists. Over the limit is choice, not a fault: each
 *  pack picks the ones its job asks for. */
export function skillsCount(skills: Skill[], limit: number): { count: number; over: boolean; text: string } {
  const count = skills.filter((s) => s.name.trim()).length;
  const over = count > limit;
  return {
    count,
    over,
    text: over
      ? `${count} skills. Each tailored CV lists up to ${limit}, the ones its job asks for most.`
      : `${count} of up to ${limit} a tailored CV lists.`,
  };
}

/** Whether the skills changed since the save — what re-scores the shortlist once saved (CV-08). */
export const skillsChanged = (cv: MasterCV, saved: MasterCV) => JSON.stringify(cv.skills) !== JSON.stringify(saved.skills);

/** Whether a line's text is still as saved, so the saved insights still describe it. */
export function savedText(saved: MasterCV, id: string): string | undefined {
  for (const r of [...saved.experience, ...saved.projects]) {
    const b = r.bullets.find((x) => x.id === id);
    if (b) return b.text;
  }
  return saved.summary?.id === id ? saved.summary.text : undefined;
}

/** A share as the strip prints it. */
export const pct = (x: number) => `${Math.round(x * 100)}%`;

/** The value at an error path like `projects.1.start`, or undefined when the path isn't in the CV. */
export function valueAt(cv: MasterCV | null, path: string): unknown {
  let at: unknown = cv;
  for (const key of path.split(".")) {
    if (at === null || typeof at !== "object") return undefined;
    at = (at as Record<string, unknown>)[key];
  }
  return at;
}

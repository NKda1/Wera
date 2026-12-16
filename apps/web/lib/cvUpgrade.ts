// 7 Dec (M26): "Upgrade your CV" — the person writes a paragraph about experience the CV doesn't show
// yet, Luna writes it as bullets (`POST /cv/upgrade`), and the person stages them into the editor's
// draft. Nothing here saves: "Update CV" is the editor's own save (an edit, CV-08). Kept out of the
// components so the arithmetic — ids, where a new role goes, what staging added and how to take it
// back out — and the dialog's steps are tested on their own.

import { improvedSummary, type ImproveChange, unstageImprove } from "./cvImprove";
import { groupFor, OTHER_SKILLS } from "./skillGroups";
import type { CvLineCheck, MasterCV, Role, UpgradeKind, UpgradeProposal } from "./types";
import { withSkill } from "./upskills";

export type RoleKind = "experience" | "projects";

const pad = (n: number) => String(n).padStart(2, "0");
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** CV-04: ids are assigned once and never change when text is edited. Moved here from the editor's
 *  RolesSection (which re-exports them) so a lib can give ids without importing a component. */
export function nextBulletId(role: Role): string {
  const max = role.bullets.reduce((m, b) => {
    const n = Number(b.id.slice(role.id.length + 1));
    return b.id.startsWith(`${role.id}-`) && Number.isFinite(n) ? Math.max(m, n) : m;
  }, 0);
  return `${role.id}-${pad(max + 1)}`;
}

export function nextRoleId(cv: MasterCV, kind: RoleKind): string {
  const prefix = kind === "experience" ? "exp" : "prj";
  const taken = new Set([...cv.experience, ...cv.projects].map((r) => r.id));
  let n = (kind === "experience" ? cv.experience : cv.projects).length + 1;
  while (taken.has(`${prefix}-${n}`)) n++;
  return `${prefix}-${n}`;
}

/** `POST /cv/upgrade`'s body (the agent's `UpgradeIn`; request bodies aren't generated). */
export type UpgradeIn = {
  kind: UpgradeKind;
  text: string;
  roleId?: string;
  title?: string;
  org?: string;
  location?: string;
  start?: Role["start"];
  end?: Role["end"];
};

/** A new role's or project's own fields, as the dialog collects them. */
export type Entry = { title: string; org: string; location?: string; start: Role["start"]; end: Role["end"] };

/** What "Add to CV" stages: the bullets as the person edited them, and the skills they kept, each
 *  with the group it goes in (undefined: beside its kind, as `withSkill` places it). */
export type Staged = {
  kind: UpgradeKind;
  roleId?: string;
  entry?: Entry;
  bullets: string[];
  skills: { name: string; group?: string }[];
};

/** What staging added to the draft, so the panel can name it and take it back out. */
export type UpgradeChange = {
  kind: UpgradeKind;
  roleId: string;
  label: string;
  created: boolean;
  bulletIds: string[];
  skills: string[];
};

/** 15 Dec (M49): an upgrade's lines, or the lines "Improve with Luna" changed (`cvImprove`). */
export type StagedChange = UpgradeChange | ImproveChange;

/** A key for the panel's list that stays the same while the list changes around it. */
export const changeKey = (c: StagedChange, i: number) =>
  c.kind === "improve" ? `improve-${c.lines[0]?.id ?? (c.summary ? "summary" : "skills")}-${i}` : `${c.roleId}-${c.bulletIds[0] ?? c.skills[0] ?? i}`;

export const kindOf = (kind: UpgradeKind): RoleKind => (kind === "new_project" || kind === "add_to_project" ? "projects" : "experience");

/** A role as the panel and the picker name it: "AI Intern, ITU". */
export const roleLabel = (r: Pick<Role, "title" | "org">) => [r.title.trim(), r.org.trim()].filter(Boolean).join(", ") || "Untitled";

/** A date as something to sort by: "2025" is January 2025, blank is none. */
const sortable = (ym: string) => (/^\d{4}$/.test(ym) ? `${ym}-01` : ym);

/** Where a new entry goes: before the first one that started earlier, so "newest first" holds. An
 *  undated one goes last. */
function placeOf(list: Role[], start: string): number {
  if (!start) return list.length;
  const at = list.findIndex((r) => !!r.start && sortable(r.start) < sortable(start));
  return at < 0 ? list.length : at;
}

function withEntry(cv: MasterCV, kind: RoleKind, entry: Entry, bullets: string[]): { cv: MasterCV; roleId: string } {
  const roleId = nextRoleId(cv, kind);
  const location = entry.location?.trim();
  const role: Role = { id: roleId, title: entry.title.trim(), org: entry.org.trim(), ...(location ? { location } : {}), start: entry.start, end: entry.end, bullets: [] };
  const list = [...cv[kind]];
  list.splice(placeOf(list, entry.start), 0, role);
  return { cv: withLines({ ...cv, [kind]: list }, roleId, bullets), roleId };
}

/** A new role under Experience, with its first lines. */
export const withRole = (cv: MasterCV, entry: Entry, bullets: string[]) => withEntry(cv, "experience", entry, bullets);

/** A new project under Projects, with its first lines. */
export const withProject = (cv: MasterCV, entry: Entry, bullets: string[]) => withEntry(cv, "projects", entry, bullets);

/** `texts` as new lines at the end of the role or project `roleId`, each with the next id. Blank
 *  ones are skipped; the same CV back when the role is gone. */
export function withLines(cv: MasterCV, roleId: string, texts: string[]): MasterCV {
  const kind: RoleKind | null = cv.experience.some((r) => r.id === roleId) ? "experience" : cv.projects.some((r) => r.id === roleId) ? "projects" : null;
  const lines = texts.map((t) => t.trim()).filter(Boolean);
  if (!kind || !lines.length) return cv;
  const list = cv[kind].map((r) => {
    if (r.id !== roleId) return r;
    let role = r;
    for (const text of lines) role = { ...role, bullets: [...role.bullets, { id: nextBulletId(role), text, tags: [] }] };
    return role;
  });
  return { ...cv, [kind]: list };
}

/** The draft with a staged proposal in it, and what it added. Skills go in with `withSkill` (none
 *  the list names already); "Other skills" is no group. */
export function applyProposal(cv: MasterCV, staged: Staged): { cv: MasterCV; change: UpgradeChange } {
  const kind = kindOf(staged.kind);
  let next: MasterCV;
  let roleId: string;
  if (staged.entry) {
    ({ cv: next, roleId } = withEntry(cv, kind, staged.entry, staged.bullets));
  } else {
    roleId = staged.roleId ?? "";
    next = withLines(cv, roleId, staged.bullets);
  }
  const before = new Set([...cv.experience, ...cv.projects].flatMap((r) => r.bullets.map((b) => b.id)));
  const role = next[kind].find((r) => r.id === roleId);
  const bulletIds = (role?.bullets ?? []).map((b) => b.id).filter((id) => !before.has(id));
  const skills: string[] = [];
  for (const s of staged.skills) {
    const added = withSkill(next, s.name, s.group === OTHER_SKILLS ? null : s.group);
    if (added !== next) skills.push(added.skills[added.skills.length - 1].name);
    next = added;
  }
  return { cv: next, change: { kind: staged.kind, roleId, label: role ? roleLabel(role) : "", created: !!staged.entry, bulletIds, skills } };
}

/** The draft without what `change` staged: its lines, its role if staging made it, and its skills.
 *  15 Dec (M49): an improvement puts back each line's text as it was (`unstageImprove`). */
export function unstage(cv: MasterCV, change: StagedChange): MasterCV {
  if (change.kind === "improve") return unstageImprove(cv, change);
  const kind = kindOf(change.kind);
  const ids = new Set(change.bulletIds);
  const list = change.created
    ? cv[kind].filter((r) => r.id !== change.roleId)
    : cv[kind].map((r) => (r.id === change.roleId ? { ...r, bullets: r.bullets.filter((b) => !ids.has(b.id)) } : r));
  const names = new Set(change.skills);
  return { ...cv, [kind]: list, skills: cv.skills.filter((s) => !names.has(s.name)) };
}

/** The staged list's line: "2 new lines under AI Intern, ITU · 3 skills". */
export function stagedSummary(change: StagedChange): string {
  if (change.kind === "improve") return improvedSummary(change);
  const lines = change.bulletIds.length;
  const head = change.created
    ? `New ${kindOf(change.kind) === "projects" ? "project" : "role"}: ${change.label} with ${plural(lines, "line")}`
    : `${plural(lines, "new line")} under ${change.label}`;
  return change.skills.length ? `${head} · ${plural(change.skills.length, "skill")}` : head;
}

// ---- the dialog ----

export const TEXT_MIN = 40;
export const TEXT_MAX = 3000;
export const TEXT_HINT = "What was the goal, what got in the way, what you did, what changed (numbers if you have them), and the tools you used.";

export type UpgradeForm = {
  kind: UpgradeKind;
  roleId: string;
  title: string;
  org: string;
  location: string;
  start: string;
  end: string;
  text: string;
};

export type ReviewSkill = { name: string; group?: string; keep: boolean };

/** The "Upgrade your CV" dialog, step by step: writing the paragraph (with the role to add to, or
 *  the new entry's fields), Luna writing, the bullets and skills to review, or the call failed (Try
 *  again sends the same form). Nothing is saved in any step; "Add to CV" stages into the draft. */
export type UpgradeView =
  | { step: "write"; form: UpgradeForm; errors?: Record<string, string> }
  | { step: "writing"; form: UpgradeForm }
  | { step: "review"; form: UpgradeForm; bullets: string[]; skills: ReviewSkill[]; model: string }
  | { step: "failed"; form: UpgradeForm; message: string };

export type UpgradeDeps = { upgrade: (body: UpgradeIn) => Promise<UpgradeProposal> };

export type EntryOption = { id: string; label: string };

/** The roles (or projects) an "Add to…" can pick, as the draft has them. */
export const entryOptions = (cv: MasterCV, kind: RoleKind): EntryOption[] => cv[kind].map((r) => ({ id: r.id, label: roleLabel(r) }));

/** A fresh form for `kind`: an add starts on the first role or project; a new role on "present". */
export function blankForm(kind: UpgradeKind, cv: MasterCV): UpgradeForm {
  const adding = kind === "add_to_role" || kind === "add_to_project";
  return {
    kind,
    roleId: adding ? (cv[kindOf(kind)][0]?.id ?? "") : "",
    title: "",
    org: "",
    location: "",
    start: "",
    end: kind === "new_role" ? "present" : "",
    text: "",
  };
}

/** What the form still needs before Luna is asked, by field — the agent refuses the same things. */
export function formProblems(form: UpgradeForm): Record<string, string> {
  const out: Record<string, string> = {};
  const n = form.text.trim().length;
  if (n < TEXT_MIN) out.text = `Write at least ${TEXT_MIN} characters, so Luna has something to work from`;
  if (n > TEXT_MAX) out.text = `Keep it to ${TEXT_MAX.toLocaleString("en-GB")} characters`;
  if (form.kind === "add_to_role" || form.kind === "add_to_project") {
    if (!form.roleId) out.roleId = form.kind === "add_to_role" ? "Pick a role" : "Pick a project";
    return out;
  }
  const project = form.kind === "new_project";
  if (!form.title.trim()) out.title = project ? "Add what you did there" : "Add a title";
  if (!form.org.trim()) out.org = project ? "Add the project's name" : "Add an organisation";
  if (!project && !form.start) out.start = "Add when it started";
  if (!project && !form.end) out.end = "Add when it ended, or tick present";
  // By the year alone when either date is a year alone: "2025" to "2025-03" is fine.
  const by = form.start.length === 4 || form.end.length === 4 ? 4 : 7;
  if (form.start && form.end && form.end !== "present" && form.end.slice(0, by) < form.start.slice(0, by)) out.end = "It can't end before it starts";
  return out;
}

export function upgradeBody(form: UpgradeForm): UpgradeIn {
  const text = form.text.trim();
  if (form.kind === "add_to_role" || form.kind === "add_to_project") return { kind: form.kind, text, roleId: form.roleId };
  const location = form.location.trim();
  return {
    kind: form.kind,
    text,
    title: form.title.trim(),
    org: form.org.trim(),
    ...(location ? { location } : {}),
    start: form.start as Role["start"],
    end: form.end as Role["end"],
  };
}

/** After "Write my bullets": Luna's proposal, every skill ticked and placed — the group she gave,
 *  else beside its kind on a grouped CV (`groupFor`). A refusal that names fields goes back to the
 *  form with them; any other failure is the failed step. Reads only: `UpgradeDeps` has no save. */
export async function upgradeFlow(form: UpgradeForm, cv: MasterCV, deps: UpgradeDeps, show: (v: UpgradeView) => void): Promise<void> {
  show({ step: "writing", form });
  try {
    const p = await deps.upgrade(upgradeBody(form));
    const skills = p.skills.map((s) => ({ name: s.name, group: s.group ?? groupFor(s.name, cv.skills), keep: true }));
    show({ step: "review", form, bullets: p.bullets, skills, model: p.model });
  } catch (err) {
    const fields = err && typeof err === "object" && "fields" in err ? (err as { fields?: Record<string, string> }).fields : undefined;
    if (fields && Object.keys(fields).length) show({ step: "write", form, errors: fields });
    else show({ step: "failed", form, message: err instanceof Error && err.message ? err.message : "Luna couldn't write your bullets." });
  }
}

/** The review as something to stage: the lines as edited (blank ones dropped) and the ticked skills. */
export function stagedFrom(view: Extract<UpgradeView, { step: "review" }>): Staged {
  const { form } = view;
  const adding = form.kind === "add_to_role" || form.kind === "add_to_project";
  const location = form.location.trim();
  return {
    kind: form.kind,
    ...(adding
      ? { roleId: form.roleId }
      : { entry: { title: form.title, org: form.org, ...(location ? { location } : {}), start: form.start as Role["start"], end: form.end as Role["end"] } }),
    bullets: view.bullets.map((b) => b.trim()).filter(Boolean),
    skills: view.skills.filter((s) => s.keep).map((s) => ({ name: s.name, ...(s.group ? { group: s.group } : {}) })),
  };
}

/** A line's length and whether it has a figure, checked here while it is edited in the dialog — the
 *  agent's verb check runs on the draft once it is staged. Undefined when there's nothing to say,
 *  so `LineChecks` doesn't claim a verb check it didn't make. */
export function quickCheck(text: string): CvLineCheck | undefined {
  const words = text.trim().split(/\s+/).filter(Boolean).length;
  if (!words) return undefined;
  const issues: CvLineCheck["issues"] = [];
  if (words > 32) issues.push("too_long");
  else if (words < 6) issues.push("too_short");
  if (!/\d/.test(text)) issues.push("no_number");
  return issues.length ? { issues, suggestions: [], words } : undefined;
}

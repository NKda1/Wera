// 15 Dec (M49): "Improve with Luna" — the whole master CV, shorter and stronger, with the keywords the
// person's jobs ask for. Step one lists the keywords (`GET /cv/improve/keywords`): the ones the CV
// already backs, offered by default, and the gaps, ticked only where true. Then one call
// (`POST /cv/improve`) rewrites the summary, every bullet and the skills list; the person accepts or
// rejects each changed line, and the accepted ones are staged into the editor's draft. Nothing here
// saves: "Update CV" is the editor's own save (an edit, CV-08). Kept out of the components so the
// staging, its undo and the dialog's steps are tested on their own.

import { groupFor, OTHER_SKILLS } from "./skillGroups";
import type { ImproveKeywords, ImproveProposal, MasterCV, Skill } from "./types";

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** `POST /cv/improve`'s body (the agent's `ImproveIn`; request bodies aren't generated): the gaps the
 *  person ticked as true, and the backed keywords they unticked. */
export type ImproveIn = { gaps: string[]; skip: string[] };

/** What staging an improvement changed in the draft, so the panel can name it and put it back. */
export type ImproveChange = {
  kind: "improve";
  lines: { id: string; before: string; after: string }[];
  summary?: { before: string; after: string; generated?: boolean };
  skills?: { before: Skill[]; after: Skill[]; added: string[] };
};

/** Which of Luna's changes the person keeps: the summary, the skills list and each line by id. */
export type Accept = { summary: boolean; skills: boolean; lines: Record<string, boolean> };

type Chosen = { words: ImproveKeywords; ticked: string[]; skip: string[] };

/** The dialog, step by step: the keywords loading (or not), the keywords to choose, Luna working, her
 *  changes to review, or the call failed (Try again sends the same choices). Nothing is saved in any
 *  step; "Stage accepted" puts the accepted lines into the draft. */
export type ImproveView =
  | { step: "loading" }
  | { step: "unavailable"; message: string }
  | ({ step: "keywords" } & Chosen)
  | ({ step: "working" } & Chosen)
  | ({ step: "review"; proposal: ImproveProposal; accept: Accept } & Chosen)
  | ({ step: "failed"; message: string } & Chosen);

export type ImproveDeps = {
  keywords: () => Promise<ImproveKeywords>;
  improve: (body: ImproveIn) => Promise<ImproveProposal>;
};

const messageOf = (err: unknown, fallback: string) => (err instanceof Error && err.message ? err.message : fallback);

/** Step one: the keywords, every backed one kept and no gap ticked. */
export async function loadKeywords(deps: ImproveDeps, show: (v: ImproveView) => void): Promise<void> {
  show({ step: "loading" });
  try {
    show({ step: "keywords", words: await deps.keywords(), ticked: [], skip: [] });
  } catch (err) {
    show({ step: "unavailable", message: messageOf(err, "Couldn't load your keywords.") });
  }
}

/** Every change Luna proposed, accepted: what the review starts with, and "Accept all". */
export function acceptAllOf(p: ImproveProposal): Accept {
  return { summary: !!p.summary, skills: !!p.skills, lines: Object.fromEntries(p.lines.map((l) => [l.id, true])) };
}

/** "Improve my CV": Luna's proposal, every change accepted. Reads only: `ImproveDeps` has no save. */
export async function improveFlow(chosen: Chosen, deps: ImproveDeps, show: (v: ImproveView) => void): Promise<void> {
  const { words, ticked, skip } = chosen;
  show({ step: "working", words, ticked, skip });
  try {
    const proposal = await deps.improve({ gaps: ticked, skip });
    show({ step: "review", words, ticked, skip, proposal, accept: acceptAllOf(proposal) });
  } catch (err) {
    show({ step: "failed", words, ticked, skip, message: messageOf(err, "Luna couldn't improve your CV.") });
  }
}

/** How many changes are accepted, each line, the summary and the skills list counting one. */
export function acceptedCount(proposal: ImproveProposal, accept: Accept): number {
  return (proposal.summary && accept.summary ? 1 : 0) + (proposal.skills && accept.skills ? 1 : 0) + proposal.lines.filter((l) => accept.lines[l.id]).length;
}

/** A name in or out of a list, as a checkbox sets it. */
export const toggled = (list: string[], name: string, on: boolean) => (on ? [...new Set([...list, name])] : list.filter((n) => n !== name));

// ---- staging ----

/** Two names are one skill when they differ only in case, spaces, dots, hyphens or underscores — the
 *  agent's `llm_outputs.skill_key`. */
export const improveSkillKey = (name: string) => name.normalize("NFKC").toLowerCase().replace(/[\s._-]+/g, "");

/** The skills list as Luna tidied it, from the draft's own skills: each kept skill keeps its group,
 *  level and aliases (a merged duplicate's aliases too) under the name as cased; an added one goes
 *  in beside its kind on a grouped CV (`groupFor`), else ungrouped. Anything the list left out goes back at the end. */
export function tidiedSkills(skills: Skill[], after: string[]): Skill[] {
  const out: Skill[] = [];
  const placed = new Set<string>();
  for (const name of after) {
    const key = improveSkillKey(name);
    if (!name.trim() || placed.has(key)) continue;
    placed.add(key);
    const same = skills.filter((s) => improveSkillKey(s.name) === key);
    if (!same.length) {
      const group = groupFor(name, skills);
      out.push({ name, ...(group && group !== OTHER_SKILLS ? { group } : {}) }); // "Other skills" is no group
      continue;
    }
    const aliases = [...new Set(same.flatMap((s) => [...(s.aliases ?? []), s.name]))].filter((a) => a !== name && improveSkillKey(a) !== key);
    const first: Skill = { ...same[0], name };
    delete first.aliases;
    out.push({ ...first, ...(aliases.length ? { aliases } : {}) });
  }
  for (const s of skills) {
    if (!placed.has(improveSkillKey(s.name))) {
      placed.add(improveSkillKey(s.name));
      out.push(s);
    }
  }
  return out;
}

/** The draft with the accepted changes in it, and what changed. A line goes in only while the draft
 *  still says what Luna read (the saved CV): one the person has edited or removed since is left as
 *  it is and counted in `skipped`. `change` is null when nothing went in. */
export function applyImprove(cv: MasterCV, proposal: ImproveProposal, accept: Accept): { cv: MasterCV; change: ImproveChange | null; skipped: number } {
  let skipped = 0;
  const change: ImproveChange = { kind: "improve", lines: [] };
  let next = cv;

  const s = proposal.summary;
  if (s && accept.summary) {
    if (next.summary && next.summary.text === s.before) {
      const { generated, ...rest } = next.summary;
      // Any edit makes a written summary the person's own (TAIL-07): the flag goes, as the editor drops it.
      next = { ...next, summary: { ...rest, text: s.after } };
      change.summary = { before: s.before, after: s.after, ...(generated ? { generated } : {}) };
    } else skipped++;
  }

  const wanted = new Map(proposal.lines.filter((l) => accept.lines[l.id]).map((l) => [l.id, l]));
  const done = new Set<string>();
  for (const kind of ["experience", "projects"] as const) {
    next = {
      ...next,
      [kind]: next[kind].map((r) => ({
        ...r,
        bullets: r.bullets.map((b) => {
          const l = wanted.get(b.id);
          if (!l || done.has(b.id) || b.text !== l.before) return b;
          done.add(b.id);
          change.lines.push({ id: b.id, before: l.before, after: l.after });
          return { ...b, text: l.after };
        }),
      })),
    };
  }
  skipped += wanted.size - done.size;

  const k = proposal.skills;
  if (k && accept.skills) {
    const names = next.skills.map((x) => x.name);
    if (names.length === k.before.length && names.every((n, i) => n === k.before[i])) {
      const after = tidiedSkills(next.skills, k.after);
      change.skills = { before: next.skills, after, added: k.added };
      next = { ...next, skills: after };
    } else skipped++;
  }

  const any = change.lines.length || change.summary || change.skills;
  return { cv: any ? next : cv, change: any ? change : null, skipped };
}

/** The draft without an improvement: each line, the summary and the skills list back as they were —
 *  where the draft still says what was staged, so an edit made since isn't undone. Skills edited
 *  since lose only the ones the improvement added. */
export function unstageImprove(cv: MasterCV, change: ImproveChange): MasterCV {
  const back = new Map(change.lines.map((l) => [l.id, l]));
  const roles = (list: MasterCV["experience"]) =>
    list.map((r) => ({ ...r, bullets: r.bullets.map((b) => (back.get(b.id)?.after === b.text ? { ...b, text: back.get(b.id)!.before } : b)) }));
  let next: MasterCV = { ...cv, experience: roles(cv.experience), projects: roles(cv.projects) };
  const s = change.summary;
  if (s && next.summary?.text === s.after) next = { ...next, summary: { ...next.summary, text: s.before, ...(s.generated ? { generated: true } : {}) } };
  const k = change.skills;
  if (k) {
    const same = JSON.stringify(next.skills) === JSON.stringify(k.after);
    const added = new Set(k.added.map(improveSkillKey));
    next = { ...next, skills: same ? k.before : next.skills.filter((x) => !added.has(improveSkillKey(x.name))) };
  }
  return next;
}

/** The staged list's line: "Improved 3 lines · skills tidied (2 added)". */
export function improvedSummary(change: ImproveChange): string {
  const n = change.lines.length + (change.summary ? 1 : 0);
  const k = change.skills;
  const skills = k ? `skills tidied${k.added.length ? ` (${plural(k.added.length, "added", "added")})` : ""}` : "";
  if (!n) return skills ? `Skills list ${skills.slice("skills ".length)}` : "Improved nothing";
  return skills ? `Improved ${plural(n, "line")} · ${skills}` : `Improved ${plural(n, "line")}`;
}

// ---- the review ----

export type DiffPart = { text: string; changed: boolean };

/** Before and after by word, each word marked where the other side doesn't have it (a longest common
 *  subsequence), so the review can show what Luna cut and what she wrote. */
export function wordDiff(before: string, after: string): { before: DiffPart[]; after: DiffPart[] } {
  const a = before.split(/\s+/).filter(Boolean);
  const b = after.split(/\s+/).filter(Boolean);
  const same = (x: string, y: string) => x.toLowerCase().replace(/[.,;:]$/, "") === y.toLowerCase().replace(/[.,;:]$/, "");
  const n = a.length;
  const m = b.length;
  const lcs: number[][] = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) lcs[i][j] = same(a[i], b[j]) ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
  const left: DiffPart[] = [];
  const right: DiffPart[] = [];
  let i = 0;
  let j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && same(a[i], b[j])) {
      left.push({ text: a[i++], changed: false });
      right.push({ text: b[j++], changed: false });
    } else if (j < m && (i >= n || lcs[i][j + 1] >= lcs[i + 1][j])) right.push({ text: b[j++], changed: true });
    else left.push({ text: a[i++], changed: true });
  }
  return { before: left, after: right };
}

/** Whether the CV has anything for Luna to improve: a summary or a line. */
export const hasLines = (cv: MasterCV) => !!cv.summary?.text.trim() || [...cv.experience, ...cv.projects].some((r) => r.bullets.some((b) => b.text.trim()));

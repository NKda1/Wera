// The Upskills page's arithmetic (20 Nov), kept out of the components so it is tested on its own.
//
// The agent sends two views of the same market: the scored jobs only, and the same with the jobs
// the CV nearly matched counted in (UPSK-06). Each carries its own charts, so the page picks a view
// and then scopes it — by category, and by which statuses the reader wants to see — without asking
// the agent again. Only the window (`?days=`) needs a new report.

import type { CategoryCoverage, Coverage, EducationDemand, MasterCV, NextMove, QuickWin, Role, SkillDemand, Upskill, UpskillsLine, UpskillsReport } from "./types";
import { groupFor } from "./skillGroups";

export type Status = "covered" | "quick_win" | "missing";
/** One order everywhere, so the colours read the same on every chart. */
export const STATUSES: Status[] = ["covered", "quick_win", "missing"];

export const WINDOWS = [30, 60, 90];
export const CATEGORIES: { id: string; label: string }[] = [
  { id: "all", label: "All" },
  { id: "hard_skill", label: "Skills" },
  { id: "tool", label: "Tools" },
  { id: "methodology", label: "Methods" },
  { id: "qualification", label: "Qualifications" },
  // The agent's bucket for a keyword the post gave no kind (`by_category`'s "other"): a category
  // bar can be clicked to it, so the URL and the chips know it too.
  { id: "other", label: "Other" },
];
export const CATEGORY_NAMES: Record<string, string> = {
  hard_skill: "Skills",
  tool: "Tools",
  methodology: "Methods",
  qualification: "Qualifications",
  other: "Other",
};
// The most-asked skills charted. Past fifteen the bars are one or two jobs each, which is the
// table's job, not a chart's.
export const CHARTED = 15;
const NONE: Coverage = { covered: 0, quickWins: 0, missing: 0, nearCovered: 0, nearQuickWins: 0, nearMissing: 0 };

/** Everything the URL says about what the page shows. `show` is the statuses in view, in
 *  `STATUSES` order; all three by default. `?view=missing` is "Only what I'm missing". */
export type Filters = { days: number; category: string; near: boolean; show: Status[]; family: string | null };

export function parseFilters(params: { days?: string; category?: string; near?: string; view?: string; family?: string }): Filters {
  const days = WINDOWS.includes(Number(params.days)) ? Number(params.days) : 60;
  const category = CATEGORIES.some((c) => c.id === params.category) ? params.category! : "all";
  const asked = new Set((params.view ?? "").split(","));
  const show = STATUSES.filter((s) => asked.has(s));
  // UPSK-06: the near misses count unless switched off.
  // UPSK-07 (21 Nov): one kind of role ("quantitative"), filtered in the agent like the window.
  const family = params.family && /^[a-z]{2,32}$/.test(params.family) ? params.family : null;
  return { days, category, near: params.near !== "0", show: show.length ? show : STATUSES, family };
}

/** The page's address for these filters: defaults left out, so a plain link stays plain. */
export function filtersHref(f: Filters): string {
  const parts = [`days=${f.days}`];
  if (f.family) parts.push(`family=${f.family}`);
  if (f.category !== "all") parts.push(`category=${f.category}`);
  if (!f.near) parts.push("near=0");
  if (f.show.length && f.show.length < STATUSES.length) parts.push(`view=${f.show.join(",")}`);
  return `/upskills?${parts.join("&")}`;
}

const ordered = (s: Iterable<Status>): Status[] => {
  const set = new Set(s);
  return STATUSES.filter((x) => set.has(x));
};

/** "Only what I'm missing": the skills the CV doesn't show, covered ones hidden. */
export const missingOnly = (show: Status[]) => show.includes("missing") && !show.includes("covered");

/** The switch: on shows the gaps alone (quick wins too if they were already in view); off shows
 *  everything again. */
export function toggleMissingOnly(show: Status[]): Status[] {
  if (missingOnly(show)) return STATUSES;
  return show.includes("quick_win") && show.length < STATUSES.length ? ordered(["missing", "quick_win"]) : ["missing"];
}

/** "With quick wins", inside the missing-only view: the skills a CV line already shows. */
export function toggleQuickWins(show: Status[]): Status[] {
  return show.includes("quick_win") ? ordered(show.filter((s) => s !== "quick_win")) : ordered([...show, "quick_win"]);
}

/** A click on a status (a donut segment, a legend key): show only it, or everything again when it
 *  already was the only one. */
export function focusStatus(show: Status[], s: Status): Status[] {
  return show.length === 1 && show[0] === s ? STATUSES : [s];
}

/** A click on a category bar: that category, or all of them again. */
export const focusCategory = (current: string, c: string) => (current === c ? "all" : c);

/** One view of the market, the same shape whichever it is. `nearMisses` is 0 without them. */
export type View = {
  jobs: number;
  nearMisses: number;
  nearWeight: number;
  missing: Upskill[];
  quickWins: QuickWin[];
  demand: SkillDemand[];
  coverage: Coverage;
  byCategory: CategoryCoverage[];
  education?: EducationDemand | null;
  /** UPSK-08 (23 Nov): the top gaps as next moves, grouped by kind in the agent. */
  nextMoves: NextMove[];
};

/** A demand row with every 20 Nov field filled in: an older agent's rows are plain counts. */
const row = (d: SkillDemand): SkillDemand => ({
  ...d,
  nearMisses: d.nearMisses ?? 0,
  importance: d.importance ?? d.jobs,
  nearImportance: d.nearImportance ?? 0,
  poor: d.poor ?? 0,
});

/** The view the switch picks. An agent still running the code from before 20 Nov sends a near-miss
 *  view with only its gaps and education (seen live, 20 Nov: the page threw on its missing
 *  `quickWins`); the charts then fall back to the scored jobs' rather than breaking the page. */
export function pickView(report: UpskillsReport, near: boolean): View {
  const v = near ? report.withNearMisses : undefined;
  if (v) {
    const charted = Array.isArray(v.demand);
    return {
      jobs: v.jobsConsidered || report.jobsConsidered,
      nearMisses: charted ? v.nearMisses : 0,
      nearWeight: v.nearWeight ?? 0.5,
      missing: v.missing ?? report.missing,
      quickWins: v.quickWins ?? report.quickWins,
      demand: (charted ? v.demand : report.demand).map(row),
      coverage: v.coverage ?? report.coverage,
      byCategory: v.byCategory ?? report.byCategory,
      education: v.education,
      nextMoves: v.nextMoves ?? report.nextMoves ?? [],
    };
  }
  return {
    jobs: report.jobsConsidered,
    nearMisses: 0,
    nearWeight: 0.5,
    missing: report.missing,
    quickWins: report.quickWins,
    demand: report.demand.map(row),
    coverage: report.coverage,
    byCategory: report.byCategory,
    education: report.education,
    // `?? []`: an agent from before 23 Nov sends none.
    nextMoves: report.nextMoves ?? [],
  };
}

/** One status's asks in a coverage: on the list, and nearly matched. */
export function asksOf(c: Coverage, s: Status): { list: number; near: number } {
  // `?? 0`: a report from before 20 Nov has no near-miss tallies.
  if (s === "covered") return { list: c.covered ?? 0, near: c.nearCovered ?? 0 };
  if (s === "quick_win") return { list: c.quickWins ?? 0, near: c.nearQuickWins ?? 0 };
  return { list: c.missing ?? 0, near: c.nearMissing ?? 0 };
}

/** A status's asks as the charts draw them: a near-miss ask counts `weight` (0.5) of one, the
 *  weight the gap list gives a near miss. */
export const weighted = (c: Coverage, s: Status, weight: number) => {
  const a = asksOf(c, s);
  return a.list + weight * a.near;
};

export const weightedTotal = (c: Coverage, weight: number) => STATUSES.reduce((n, s) => n + weighted(c, s, weight), 0);

/** Plain counts: every ask, on the list and nearly matched. */
export function askCounts(c: Coverage): { list: number; near: number } {
  return STATUSES.reduce((t, s) => ({ list: t.list + asksOf(c, s).list, near: t.near + asksOf(c, s).near }), { list: 0, near: 0 });
}

/** The share (0–1) of what the jobs ask for that these statuses take, near misses at their weight. */
export function shareOf(c: Coverage, statuses: Status[], weight: number): number {
  const total = weightedTotal(c, weight);
  return total ? statuses.reduce((n, s) => n + weighted(c, s, weight), 0) / total : 0;
}

/** How much a demand row matters, what its bar is drawn by: each job's lift, a near miss half. */
export const importanceOf = (d: SkillDemand) => (d.importance ?? d.jobs) + (d.nearImportance ?? 0);

/** More than half the jobs asking matched the CV poorly (`upskills.POOR`, a fit of 6 or less). */
export const mostlyPoor = (x: { poor: number; jobs: number; nearMisses: number }) => x.poor * 2 > x.jobs + x.nearMisses;

/** Whether a skill is of this kind; "other" holds the skills with none, as the agent counts them. */
export function inCategory(category: string, x: { category?: string | null }): boolean {
  if (category === "all") return true;
  return category === "other" ? !x.category || x.category === "other" : x.category === category;
}

/** What the page shows for these filters: every chart, list and figure cut to the same slice. */
export function scope(view: View, f: Pick<Filters, "category" | "show">) {
  const ofKind = (x: { category?: string | null }) => inCategory(f.category, x);
  const shown = (s: Status) => f.show.includes(s);
  const asked = view.demand.filter(ofKind);
  const top = asked.slice(0, CHARTED);
  const coverage = f.category === "all" ? view.coverage : (view.byCategory.find((c) => c.category === f.category) ?? NONE);
  return {
    // The figures read the whole category, whatever the status filter: "3 of 15" needs the 15.
    top,
    demand: asked.filter((d) => shown(d.status)).slice(0, CHARTED),
    coverage,
    byCategory: view.byCategory.filter((c) => askCounts(c).list + askCounts(c).near > 0),
    missing: shown("missing") ? view.missing.filter(ofKind) : [],
    quickWins: shown("quick_win") ? view.quickWins.filter(ofKind) : [],
    // The figure counts every quick win of the kind, whatever the status filter.
    allQuickWins: view.quickWins.filter(ofKind).length,
    // What the qualifications part of the education card lists, in the category's own terms.
    qualifications: shown("missing") ? view.missing.filter((u) => u.category === "qualification") : [],
    shownOnCv: top.filter((d) => d.status !== "missing").length,
    biggestGap: asked.find((d) => d.status === "missing"),
  };
}

/** "6 jobs on your list · 14 you nearly matched", or "6 of 40 jobs" without near misses. */
export function jobsAsking(x: { jobs: number; nearMisses: number }, of: number): string {
  if (!x.nearMisses) return `${x.jobs} of ${of} job${of === 1 ? "" : "s"}`;
  return `${x.jobs} on your list · ${x.nearMisses} you nearly matched`;
}

/** UPSK-08 (22 Nov): the analyst's words for a gap row, as the table shows them. `who` sits beside
 * "Mostly asked by …" when the row has one, else on its own; `also` names the spellings merged
 * into the row ("also written as Data Build Tool"), never the row's own term. */
export function gapNotes(u: { term: string; evidence?: string | null; familyNote?: string | null; merged?: string[] }): {
  evidence: string | null;
  who: string | null;
  also: string | null;
} {
  const merged = (u.merged ?? []).filter((t, i, all) => t.toLowerCase() !== u.term.toLowerCase() && all.indexOf(t) === i);
  return {
    evidence: u.evidence?.trim() || null,
    who: u.familyNote?.trim() || null,
    also: merged.length ? `also written as ${merged.join(", ")}` : null,
  };
}

/** UPSK-08 (23 Nov): "Your next moves" as one calm list. The agent groups its top gaps by kind;
 *  the card shows each move's kind as a badge instead, so the list runs heaviest first (`score`,
 *  the agent's weight, then the plain count), the first three in view and the rest behind
 *  "Show all". Stable: equal weights keep the agent's order. */
export const MOVE_KINDS: Record<NextMove["kind"], string> = { qualification: "Qualification", tool: "Tool", skill: "Skill" };
export const MOVES_SHOWN = 3;

export function rankMoves(moves: NextMove[]): NextMove[] {
  return [...moves].sort((a, b) => b.score - a.score || b.jobs - a.jobs);
}

/** The moves in view: the top `n`, or every one once "Show all" is pressed. `more` is how many
 *  the button would add; 0 hides it. */
export function movesInView(moves: NextMove[], all: boolean, n = MOVES_SHOWN): { shown: NextMove[]; more: number; total: number } {
  const ranked = rankMoves(moves);
  return { shown: all ? ranked : ranked.slice(0, n), more: all ? 0 : Math.max(ranked.length - n, 0), total: ranked.length };
}

/** "4 of 40 jobs ask for it", or "4 jobs on your list and 9 you nearly matched ask for it". */
export function asksFor(x: { jobs: number; nearMisses: number }, of: number): string {
  const verb = x.jobs + x.nearMisses === 1 ? "asks" : "ask";
  if (!x.nearMisses) return `${x.jobs} of ${of} job${of === 1 ? "" : "s"} ${verb} for it`;
  return `${x.jobs} job${x.jobs === 1 ? "" : "s"} on your list and ${x.nearMisses} you nearly matched ${verb} for it`;
}

/** A move's line in muted text: what would close it, from the analyst, or until it has said, how
 *  many jobs ask. */
export const moveLine = (m: NextMove, jobs: number) => m.evidence?.trim() || asksFor(m, jobs);

/** What a move's "More" disclosure holds, in reading order: how many ask (unless the line already
 *  says), who asks, and the analyst's word on which roles. */
export function moveDetails(m: NextMove, jobs: number): string[] {
  return [
    m.evidence?.trim() ? asksFor(m, jobs) : null,
    m.askedBy.length ? `Asked by ${m.askedBy.join(", ")}` : null,
    m.familyNote?.trim() || null,
  ].filter((x): x is string => !!x);
}

/** "Add to my skills": the CV with `term` added to its skills list, through the ordinary CV save,
 *  which never deletes anything (CV-08). The same CV back when the list already names it, under
 *  its name or an alias, so a second click saves nothing.
 *
 *  6 Dec: into a group on a CV that groups its skills — `group` when given, else beside the skills
 *  of its kind (`groupFor`: Kafka joins the group PostgreSQL is in), else "Other skills". A CV with
 *  no groups gets none. `null` adds it ungrouped whatever the CV does. */
export function withSkill(cv: MasterCV, term: string, group?: string | null): MasterCV {
  const name = term.trim();
  if (!name) return cv;
  const key = name.toLowerCase();
  if (cv.skills.some((s) => [s.name, ...(s.aliases ?? [])].some((n) => n.trim().toLowerCase() === key))) return cv;
  const into = group === undefined ? groupFor(name, cv.skills) : group?.trim() || undefined;
  return { ...cv, skills: [...cv.skills, into ? { name, group: into } : { name }] };
}

/** 4 Dec (M7): several skills at once — the AI summary's "Add all quick wins" — in one CV save.
 *  Each as `withSkill` adds it (none the list names already, none twice); the same CV back when
 *  nothing is new. */
export function withSkills(cv: MasterCV, terms: string[]): MasterCV {
  return terms.reduce((next, term) => withSkill(next, term), cv);
}

/** 4 Dec (M7): the CV with `text` as a new bullet at the end of the experience role `roleId` — the
 *  line Luna suggested, as the person edited it. `nextId` is the CV editor's own bullet id
 *  (`nextBulletId`), so an added line looks like one typed there. The same CV back when the text is
 *  blank or the role is gone; nothing else changes. */
export function withLine(cv: MasterCV, roleId: string, text: string, nextId: (role: Role) => string): MasterCV {
  const line = text.trim();
  const at = cv.experience.findIndex((r) => r.id === roleId);
  if (!line || at < 0) return cv;
  const role = cv.experience[at];
  const experience = cv.experience.map((r, i) => (i === at ? { ...r, bullets: [...r.bullets, { id: nextId(role), text: line, tags: [] }] } : r));
  return { ...cv, experience };
}

/** What the confirm before the first add says (23 Nov): a CV save re-scores the review list now
 *  (CV-08), within the day's scoring limit; the rest of the board is offered on Jobs. */
export function rescoreNote(jobs: number, allowance: number | null | undefined): string {
  const within =
    allowance === null || allowance === undefined
      ? ""
      : allowance === 0
        ? " Today's scoring limit is used up, so they wait for tomorrow."
        : jobs > allowance
          ? ` Today's limit allows ${allowance} more; the rest wait.`
          : " That's within today's scoring limit.";
  const what = jobs ? `about ${jobs} job${jobs === 1 ? "" : "s"} you're acting on` : "the jobs you're acting on, if any";
  return `Adding a skill changes your CV, so WERA re-scores your shortlist: ${what}.${within} The rest of your jobs are offered for re-scoring on the Jobs screen.`;
}

// ---- 4 Dec (M11): compact quick wins ----

/** "Where to start"'s quick wins as a short ranked list (the user: "just one massive big list"):
 *  the first six in view, the rest behind "Show all". */
export const WINS_SHOWN = 6;

/** Most important first — the agent's weight (`importance`, a poorly matched job's ask counting
 *  more), then the plain count. Stable: equal weights keep the agent's order. */
export function rankWins(wins: QuickWin[]): QuickWin[] {
  return [...wins].sort((a, b) => (b.importance ?? 0) - (a.importance ?? 0) || b.jobs - a.jobs);
}

/** The wins in view: the top `n`, or every one once "Show all" is pressed — or when `focus` (a
 *  chart's quick-win click) is one the top `n` leaves out. `more` is how many the button adds. */
export function winsInView(wins: QuickWin[], all: boolean, n = WINS_SHOWN, focus?: string | null): { shown: QuickWin[]; more: number; total: number } {
  const ranked = rankWins(wins);
  const open = all || (!!focus && ranked.findIndex((w) => w.term === focus) >= n);
  return { shown: open ? ranked : ranked.slice(0, n), more: open ? 0 : Math.max(ranked.length - n, 0), total: ranked.length };
}

/** "Add all (n)": the wins not on the skills list and not added on this page yet. */
export const winsToAdd = (wins: QuickWin[], added: Set<string>) => rankWins(wins).filter((w) => !w.inSkills && !added.has(w.term)).map((w) => w.term);

// ---- 4 Dec (M7, shared in M11): "I have this" — Luna's line for a skill the person has ----
// Moved here from the Upskills page's `summaryState` so the master CV's strength card asks the same way.

export type RoleOption = { id: string; label: string };

/** The "I have this" dialog for a new skill, step by step: asked ("Do you have X?"), Luna writing,
 *  the line to edit with a role to put it under, or the line failed (the skill can still be added
 *  alone). Nothing is saved in any step; only the dialog's Save or "Add skill only" saves. */
export type HaveView =
  | { step: "ask"; term: string }
  | { step: "writing"; term: string }
  | { step: "edit"; term: string; line: string; roleId: string; roles: RoleOption[]; model: string }
  | { step: "failed"; term: string; message: string };

export type LineDeps = { line: (term: string) => Promise<UpskillsLine>; getCv: () => Promise<MasterCV> };

export const roleOptions = (cv: MasterCV): RoleOption[] => cv.experience.map((r) => ({ id: r.id, label: r.org ? `${r.title} at ${r.org}` : r.title }));

/** After "Yes": Luna's line and the CV's roles, the line's role chosen when the CV still has it
 *  (else the first). Reads only — `LineDeps` has no save — so a "Yes" alone never changes the CV. */
export async function suggestLine(term: string, deps: LineDeps, show: (v: HaveView) => void): Promise<void> {
  show({ step: "writing", term });
  try {
    const [line, cv] = await Promise.all([deps.line(term), deps.getCv()]);
    const roles = roleOptions(cv);
    const roleId = roles.some((r) => r.id === line.roleId) ? line.roleId : (roles[0]?.id ?? "");
    show({ step: "edit", term, line: line.line, roleId, roles, model: line.model });
  } catch (err) {
    show({ step: "failed", term, message: err instanceof Error && err.message ? err.message : "Luna couldn't suggest a line." });
  }
}

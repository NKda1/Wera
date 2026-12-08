// 6 Dec (M23): the search profile's regenerate-and-diff, as arithmetic the dialog draws from
// (`lib/ui/ProfileDiffDialog`). Kept pure so it is tested on its own.

import type { ListDiff, MasterCV, ProfileProposalResult, ScalarDiff, SearchProfile } from "./types";

/** The fields the model proposes. Where, remote, recency, boards and channels stay the person's
 *  own, and come back from the agent unchanged — except `locations`, offered only to a profile
 *  that names nowhere (`Store.generate_profile`), and `countries` and `remote` when the job
 *  preferences (PRF-07, 1 Dec) say otherwise, which the diff then shows like any other change. */
export type MergeableField = "titles" | "skills" | "locations" | "seniority" | "exclude" | "countries" | "remote";

export type Choice = "mine" | "new";

export const LABELS: Record<string, string> = {
  titles: "Target titles",
  skills: "Top skills",
  locations: "Cities",
  seniority: "Seniority",
  exclude: "Excluding",
  countries: "Countries",
  remote: "Remote",
};

export const isList = (d: ListDiff | ScalarDiff): d is ListDiff => "added" in d;

/** The fields that would change, in the order the agent lists them. Empty: nothing to review. */
export const changedFields = (result: ProfileProposalResult) => Object.keys(result.diff);

/** Every field defaulted to the proposal: the person asked for it. Each can be switched back. */
export const defaultChoices = (result: ProfileProposalResult): Record<string, Choice> =>
  Object.fromEntries(changedFields(result).map((f) => [f, "new" as const]));

/** What Accept saves: the proposal where they chose "use new", what they had where they didn't. A
 *  field that isn't in the diff didn't change, so either side gives the same value. The proposal's
 *  skills put the ones new to the profile first (`profile_diff.new_first`), which the searches read. */
export function merged(current: SearchProfile, result: ProfileProposalResult, choices: Record<string, Choice>): SearchProfile {
  const pick = <K extends MergeableField>(field: K): SearchProfile[K] => (choices[field] === "mine" ? current[field] : result.proposed[field]);
  return {
    ...result.proposed,
    titles: pick("titles"),
    skills: pick("skills"),
    locations: pick("locations"),
    seniority: pick("seniority"),
    exclude: pick("exclude"),
    countries: pick("countries"),
    remote: pick("remote"),
  };
}

/** "Keep mine": the profile as it is, marked as checked against this CV version, which is what
 *  clears the Jobs screen's "this profile came from v4" note. */
export const keptMine = (current: SearchProfile, result: ProfileProposalResult): SearchProfile => ({
  ...current,
  generatedFromCvVersion: result.proposed.generatedFromCvVersion,
});

const norm = (s: string) => s.trim().toLowerCase();
const names = (xs: string[]) => xs.map(norm).join("\u001f");

/** Whether a CV save changed what a profile is generated from — the skills or the roles — so the
 *  CV page offers the profile diff after it. A reworded line or a new date doesn't. */
export function profileInputsChanged(before: MasterCV, after: MasterCV): boolean {
  const skills = (cv: MasterCV) => names(cv.skills.map((s) => s.name));
  const roles = (cv: MasterCV) => names([...cv.experience, ...cv.projects].map((r) => `${r.title} @ ${r.org}`));
  return skills(before) !== skills(after) || roles(before) !== roles(after);
}

import type { StudyField } from "@/lib/studyFields";
import type { FamilySuggestion, RoleFamily } from "@/lib/types";

// The agent's family order (`domain/role_family.FAMILIES`), which the QA and Upskills list them in.
export const FAMILY_ORDER: readonly RoleFamily[] = [
  "quantitative", "data", "software", "finance", "consulting", "legal", "marketing", "sales", "operations", "engineering", "health", "other",
];

/** What "Roles you fit" starts with ticked (19 Dec). A returning person's saved families win; otherwise
 *  the strong and good suggestions and the families of what they studied, in family order, each once. */
export function initialTicks(suggestions: FamilySuggestion[], field: StudyField | undefined, saved: RoleFamily[]): RoleFamily[] {
  if (saved.length) return [...saved];
  const ticked = new Set<RoleFamily>([...suggestions.filter((s) => s.fit !== "stretch").map((s) => s.family), ...(field?.families ?? [])]);
  return FAMILY_ORDER.filter((f) => ticked.has(f));
}

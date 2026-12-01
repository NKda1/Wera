import type { CvLineCheck, CvLineInsight } from "@/lib/types";
import { cn } from "@/lib/ui/cn";
import { carryNote, checkNotes } from "../_lib/editor";

/** Under each line (CV-11): its writing checks, live from the latest preview, and the keywords of
 *  recent jobs it carries, from the saved CV's insights — marked "as saved" once the text moves. */
export function LineChecks({ id, check, insight, edited }: { id: string; check?: CvLineCheck; insight?: CvLineInsight; edited: boolean }) {
  const notes = check ? checkNotes(check) : [];
  const carry = insight ? carryNote(insight.jobs, insight.terms) : null;
  if (!notes.length && !carry && !check) return null;
  return (
    <ul id={`checks-${id}`} aria-label={`How line ${id} reads`} className="mt-2 space-y-1 text-small">
      {check && !notes.length ? <li className="text-forest-700">Reads well: an action verb, a figure, a good length.</li> : null}
      {notes.map((n) => (
        <li key={n.text} className={cn(n.tone === "amber" ? "text-amber-700" : "text-ink-2")}>
          {n.text}
        </li>
      ))}
      {carry ? (
        <li className="text-ink-2">
          {carry}
          {edited ? " (as last saved)" : ""}
        </li>
      ) : null}
    </ul>
  );
}

// 4 Dec (M7): adding skills to the master CV from the Upskills page, shared by the "Where to start"
// card's quick-win chips and the AI summary's buttons. Moved out of `StartCard` so both add the
// same way: the ordinary CV save (adding only, never deleting — CV-08), one save per click however
// many skills, and a confirm before the first add, because a CV change re-scores the shortlist.

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/lib/api";
import type { MasterCV, Role } from "@/lib/types";
import { useToast } from "@/lib/ui/Toast";
import { rescoreNote, withLine, withSkill } from "@/lib/upskills";

export type CvDeps = { getCv: () => Promise<MasterCV>; putCv: (cv: MasterCV) => Promise<unknown> };

/** A new bullet to save with the skill: Luna's line as the person edited it, under the role they
 *  picked. `nextId` is the CV editor's bullet id (`nextBulletId`), passed in so this hook — on the
 *  page's first bundle with `StartCard` — doesn't pull the CV editor in with it. */
export type NewLine = { roleId: string; text: string; nextId: (role: Role) => string };

export type AddResult = { added: string[]; already: string[]; line?: { roleId: string; title: string } };

const live: CvDeps = { getCv: api.getCv, putCv: (cv) => api.putCv(cv) };

/** Reads the saved CV, adds `terms` to its skills list (and `line`, if given, as a new bullet) and
 *  saves it once — or not at all when nothing is new. Never deletes: `withSkill` and `withLine`
 *  only append. */
export async function addToCv(deps: CvDeps, terms: string[], line?: NewLine): Promise<AddResult> {
  const cv = await deps.getCv();
  const out: AddResult = { added: [], already: [] };
  let next = cv;
  for (const term of terms) {
    const after = withSkill(next, term);
    (after === next ? out.already : out.added).push(term.trim());
    next = after;
  }
  if (line) {
    const after = withLine(next, line.roleId, line.text, line.nextId);
    if (after !== next) out.line = { roleId: line.roleId, title: next.experience.find((r) => r.id === line.roleId)?.title ?? "that role" };
    next = after;
  }
  if (next !== cv) await deps.putCv(next);
  return out;
}

/** What `busy` holds while `terms` are being added. */
export const busyKey = (terms: string[]) => terms.join("\n");

const listed = (xs: string[]) => (xs.length > 1 ? `${xs.slice(0, -1).join(", ")} and ${xs.at(-1)}` : (xs[0] ?? ""));

/** The toast after an add. The single-skill wording is the one `StartCard` has always shown. */
export function addedMessage(r: AddResult): string {
  const rescoring = " Re-scoring your jobs against it…";
  if (r.line) {
    const skill = r.added.length ? `${listed(r.added)} to your skills and ` : "";
    return `Added ${skill}a line under ${r.line.title}.${rescoring}`;
  }
  if (r.added.length) return `Added ${listed(r.added)} to your skills.${rescoring}`;
  return r.already.length === 1 ? `${r.already[0]} is in your skills already.` : "Those are in your skills already.";
}

/** The page's add, with its toast and its first-time confirm. `request` asks first the first time
 *  (`asking` holds what it would add, for the confirm dialog to show) and adds straight away after;
 *  `save` adds now, for a dialog that has already said what a save sets off. `busy` is the add in
 *  flight, as `busyKey` writes it: the term, for one. */
export function useAddSkill({ rescoreJobs, allowance, deps = live }: { rescoreJobs: number; allowance?: number | null; deps?: CvDeps }) {
  const toast = useToast();
  const router = useRouter();
  const [added, setAdded] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState<string>();
  const [asking, setAsking] = useState<string[]>();
  const [agreed, setAgreed] = useState(false);

  const save = async (terms: string[], line?: NewLine): Promise<boolean> => {
    setAsking(undefined);
    setAgreed(true);
    setBusy(busyKey(terms));
    try {
      const result = await addToCv(deps, terms, line);
      setAdded((s) => new Set([...s, ...terms]));
      toast({ tone: "ok", message: addedMessage(result), action: { label: "Open CV", onClick: () => router.push("/cv") } });
      return true;
    } catch (err) {
      toast({ tone: "error", message: err instanceof Error ? err.message : `Couldn't add ${listed(terms)}.` });
      return false;
    } finally {
      setBusy(undefined);
    }
  };

  return {
    added,
    busy,
    asking,
    agreed,
    note: rescoreNote(rescoreJobs, allowance),
    request: (terms: string[]) => (agreed ? void save(terms) : setAsking(terms)),
    confirm: () => (asking ? void save(asking) : undefined),
    cancel: () => setAsking(undefined),
    save,
  };
}

/** One add flow for the page (review fix, 20 Dec): the quick wins and the right column share it, so an
 *  add in either is seen by both. */
export type SkillAdder = ReturnType<typeof useAddSkill>;

import type { CvProposal } from "./types";

// 20 Dec: the model reads every uploaded CV. When it can't (no key, budget, outage) the rule-based
// reader does, and it can be confidently wrong, so the person is asked to check every line.
/** A proposal as an import hands it back: a WERA YAML file is read exactly, by no reader, so it has no
 *  `readBy` (`app/api/cv/upload/route.ts`). */
export type ImportedCv = Omit<CvProposal, "readBy"> & Partial<Pick<CvProposal, "readBy">>;

export function readNote(proposal: Partial<Pick<CvProposal, "readBy">> | undefined): string | null {
  return proposal?.readBy === "rules"
    ? "WERA's AI reader wasn't available, so this CV was read by a simpler reader. Check every role, date and skill before you save."
    : null;
}

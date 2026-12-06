// 23 Nov (MATCH-04): jobs WERA holds only a job API's summary of. A pack drafted from one has
// almost nothing to tailor to and the ATS check almost nothing to check. 6 Dec: approving one still
// looks for the employer's ad first, but drafts from the summary when it isn't found rather than
// asking; the pack says so in Review and offers the paste that redrafts it.

/** The agent refuses a paste this short or shorter (`manual.PASTE_MIN`): it's a summary again. */
export const PASTE_MIN = 200;

/** Why a paste can't be sent yet, in words for the person; null when it can. */
export function pasteProblem(text: string): string | null {
  const n = text.trim().length;
  if (!n) return "Paste the ad first.";
  if (n <= PASTE_MIN) return `That's ${n} characters, no longer than a summary. Paste the whole ad, from the title to how to apply.`;
  return null;
}

/** The Review screen's banner on a pack drafted from a summary, and whether it can be redrafted
 *  from here — only while it waits for review; past that the pack has been used. */
export function summaryBanner(app: { fromSummary?: boolean; summaryChars?: number | null; status: string }): {
  text: string;
  redraft: boolean;
} | null {
  if (!app.fromSummary || app.status === "drafting") return null;
  const redraft = app.status === "ready_for_review" || app.status === "changes_requested";
  // 6 Dec: a card with no ad at all (an alert email's) has no summary to speak of either.
  const from = app.summaryChars ? "Drafted from a short summary of the ad." : "Drafted from the job's title and company, with no ad.";
  return { text: redraft ? `${from} Paste the full ad to redraft.` : from, redraft };
}

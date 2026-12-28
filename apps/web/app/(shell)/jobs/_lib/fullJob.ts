// 21 Dec (page speed): the Jobs list holds a brief copy of each job (the agent's `brief_job`): a few lines
// of the post and no laid-out view. A card fetches the whole job when its post is opened.
type Post = { id: string; descriptionMd: string | null; descriptionClipped: boolean };

export type PostState<T> = { kind: "none" } | { kind: "loading" } | { kind: "failed" } | { kind: "ready"; job: T };

/** What a card's post shows: the job itself when whole, the fetched job once it arrives, and never the
 * clipped lines as if they were the post. */
export function postState<T extends Post>(job: T, full: T | undefined, failed: boolean): PostState<T> {
  if (!job.descriptionMd) return { kind: "none" };
  if (!job.descriptionClipped) return { kind: "ready", job };
  if (full) return { kind: "ready", job: full };
  return failed ? { kind: "failed" } : { kind: "loading" };
}

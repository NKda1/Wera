// 4 Dec (M14): the orders the Jobs and Review screens offer, as pure functions over a list.
//
// Each returns a new array and never reorders the one it was given. The sort is stable, so jobs
// that tie keep the order they came in — for Jobs that is the server's best match (`fit` and
// MATCH-12's learned nudges), which is why "match" is no sort at all.

import type { ApplicationJob, ApplicationListItem, ScoredJob } from "./types";

export type JobSortKey = "match" | "newest" | "found" | "closing" | "company";

export const JOB_SORTS: { id: JobSortKey; label: string }[] = [
  { id: "match", label: "Best match" },
  { id: "newest", label: "Newest posted" },
  { id: "found", label: "Recently found" },
  { id: "closing", label: "Closing soon" },
  { id: "company", label: "Company A–Z" },
];

export const isJobSortKey = (v: unknown): v is JobSortKey => JOB_SORTS.some((s) => s.id === v);

type SortableJob = Pick<ScoredJob, "postedAt" | "firstSeen" | "company"> & Partial<Pick<ScoredJob, "closesAt">>;

const byName = (a: string, b: string) => a.localeCompare(b, "en", { sensitivity: "base", numeric: true });

/** Jobs in the order `key` names. `today` (an ISO date) is only for "closing", where a closing
 *  date already gone is no longer "soon". */
export function sortJobs<T extends SortableJob>(jobs: readonly T[], key: JobSortKey, today: string = new Date().toISOString().slice(0, 10)): T[] {
  const list = [...jobs];
  switch (key) {
    case "match":
      return list;
    case "newest":
      // Undated last, in the order they came: a job with no date isn't the oldest, it's unknown.
      return list.sort((a, b) => Number(!a.postedAt) - Number(!b.postedAt) || (b.postedAt ?? "").localeCompare(a.postedAt ?? ""));
    case "found":
      // `firstSeen`, not `foundBy.at`: every job has it, and it differs inside one run's results.
      return list.sort((a, b) => (b.firstSeen ?? "").localeCompare(a.firstSeen ?? ""));
    case "closing":
      return list.sort((a, b) => closingRank(a, today) - closingRank(b, today) || closingKey(a, today).localeCompare(closingKey(b, today)));
    case "company":
      return list.sort((a, b) => byName(a.company, b.company));
  }
}

/** A closing date the source gave and still to come first, soonest first; then, with none, the
 *  oldest posted (adverts run a few weeks, so those close soonest); then the rest — undated, or a
 *  closing date already past — in the order they came. */
function closingRank(job: SortableJob, today: string): number {
  if (job.closesAt && job.closesAt.slice(0, 10) >= today) return 0;
  if (!job.closesAt && job.postedAt) return 1;
  return 2;
}

function closingKey(job: SortableJob, today: string): string {
  const rank = closingRank(job, today);
  if (rank === 0) return job.closesAt!.slice(0, 10);
  if (rank === 1) return job.postedAt!;
  return "";
}

export type ApplicationSortKey = "match" | "ats" | "newest" | "company";

export const APPLICATION_SORTS: { id: ApplicationSortKey; label: string }[] = [
  { id: "match", label: "Best match" },
  { id: "ats", label: "ATS coverage" },
  { id: "newest", label: "Newest" },
  { id: "company", label: "Company A–Z" },
];

export const isApplicationSortKey = (v: unknown): v is ApplicationSortKey => APPLICATION_SORTS.some((s) => s.id === v);

type SortableApplication = Pick<ApplicationListItem, "createdAt"> & { coverage?: number | null; job: Pick<ApplicationJob, "fitTotal" | "company"> };

/** Applications in the order `key` names: the job's fit, the CV's ATS coverage of the ad (none
 *  measured last), newest drafted, or employer A–Z. Ties keep the order they came in. */
export function sortApplications<T extends SortableApplication>(apps: readonly T[], key: ApplicationSortKey): T[] {
  const list = [...apps];
  switch (key) {
    case "match":
      return list.sort((a, b) => b.job.fitTotal - a.job.fitTotal);
    case "ats":
      return list.sort((a, b) => Number(a.coverage == null) - Number(b.coverage == null) || (b.coverage ?? 0) - (a.coverage ?? 0));
    case "newest":
      return list.sort((a, b) => b.createdAt.localeCompare(a.createdAt));
    case "company":
      return list.sort((a, b) => byName(a.job.company, b.job.company));
  }
}

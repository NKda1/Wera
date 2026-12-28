import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { agent } from "@/lib/server/agent";
import { ApiError } from "@/lib/server/http";
import type { SuggestionList } from "@/lib/types";
import { NoticeToast } from "@/lib/ui/NoticeToast";
import { JobsScreen } from "./_components/JobsScreen";
import { LearningCard } from "./_components/LearningCard";

export const metadata: Metadata = { title: "Today's shortlist" };

/** A promise the page starts but may never read (a redirect to onboarding, or a section that
 *  streams): its failure must not become an unhandled rejection. Reading it still throws. */
function started<T>(p: Promise<T>): Promise<T> {
  p.catch(() => {});
  return p;
}

/**
 * A new account sets up its CV and profile first (onboarding, 30 Nov). 4 Dec (M4): the same answer
 * as `onboarded()`, read from the CV and profile this page loads anyway. `onboarded()` fetched them
 * one after the other and the page then fetched them again, so three round trips ran in series
 * before the shortlist; now there is one. The CV is still checked first, as there.
 */
async function seeded(cv: Promise<unknown>, profile: Promise<unknown>): Promise<boolean> {
  for (const result of await Promise.allSettled([cv, profile])) {
    if (result.status === "fulfilled") continue;
    if (result.reason instanceof ApiError && result.reason.code === "NOT_SEEDED") return false;
    throw result.reason;
  }
  return true;
}

export default async function JobsPage({ searchParams }: { searchParams: Promise<{ show?: string; notice?: string }> }) {
  // LIFE-03: `?show=possibly-closed` lists the jobs nothing has shown open for a week.
  const { show, notice } = await searchParams;
  const possiblyClosedOnly = show === "possibly-closed";
  // 4 Dec (M4): every call starts now, together. The job list, the profile and the CV are the first
  // paint, and the page waits for those. The boards and places (only the profile's edit dialogs and the
  // Search dialog need them) and what WERA learned stream in behind it. 21 Dec (page speed): so does the
  // meta (the counts, previews, hidden and waiting jobs, below the list); only its head is waited for.
  const cv = started(agent.getCv());
  const profile = started(agent.getProfile());
  const list = started(agent.jobList("new", possiblyClosedOnly ? "only" : undefined));
  const head = started(agent.shortlistHead());
  const meta = started(agent.shortlistMeta());
  const sites = started(agent.sites());
  const places = started(agent.places());
  // MATCH-13. Optional: the shortlist doesn't wait on, or fail for, what WERA learned.
  const suggestions = agent.learningSuggestions().catch(() => undefined);

  if (!(await seeded(cv, profile))) redirect("/onboarding");
  const [jobList, shortlistHead, searchProfile, masterCv] = await Promise.all([list, head, profile, cv]);
  const today = new Intl.DateTimeFormat("en-GB", { weekday: "long", day: "numeric", month: "long" }).format(new Date());
  // `?notice=password` after a new password is saved (3 Dec).
  return (
    <>
      <NoticeToast notice={notice} />
      <JobsScreen
        jobs={jobList.items}
        head={shortlistHead}
        meta={meta}
        profile={searchProfile}
        sites={sites}
        places={places}
        cvVersion={masterCv.version}
        today={today}
        possiblyClosed={jobList.possiblyClosed}
        showingPossiblyClosed={possiblyClosedOnly}
        learning={
          // Keyed (20 Dec, review): a large jobs payload makes React defer this element into its own chunk,
          // and an unkeyed deferred child warned "Each child in a list should have a unique key".
          <Suspense key="learning" fallback={null}>
            <Learning suggestions={suggestions} />
          </Suspense>
        }
      />
    </>
  );
}

/** MATCH-13's card, once the suggestions arrive. Nothing while they're on their way, or if they fail. */
async function Learning({ suggestions }: { suggestions: Promise<SuggestionList | undefined> }) {
  const list = await suggestions;
  return list ? <LearningCard suggestions={list} /> : null;
}

"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type ComponentProps, type ReactNode, use, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiRequestError, type Decision } from "@/lib/api";
import { formatDate, formatLocation, formatPostedAge, locationTitle, foundLabel, inNewView, isNew, previewReadMessage } from "@/lib/format";
import { isJobSortKey, JOB_SORTS, sortJobs, type JobSortKey } from "@/lib/sorting";
import type { IntakeChannel, IntakeRun, PlaceOption, ScoredJob, SearchProfile, ShortlistHead, ShortlistMeta } from "@/lib/types";
import { Button } from "@/lib/ui/Button";
import { Card } from "@/lib/ui/Card";
import { FilterChip } from "@/lib/ui/Chip";
import { cn } from "@/lib/ui/cn";
import { Dialog } from "@/lib/ui/Dialog";
import { Pill } from "@/lib/ui/Pill";
import { ScoreRing } from "@/lib/ui/ScoreRing";
import { SortSwitch } from "@/lib/ui/SortSwitch";
import { useToast } from "@/lib/ui/Toast";
import dynamic from "next/dynamic";
import { FilterMenu } from "./FilterMenu";
import { cityKey, groupCities, levelLabel, workLabel } from "./filters";
import { JobCard } from "./JobCard";
import { PreviewsSection } from "./Previews";
import { ProfileCard, type SiteOption } from "./ProfileCard";
import { RunPanel } from "./SearchRun";
import { ScrollJump } from "./ScrollJump";
import { DialogError, Streamed } from "./Streamed";
import type { Jump } from "./jump";
import { shortlistSummary } from "../_lib/summary";

// Opened on a click, so loaded on one: the dialogs stay out of the shortlist's first bundle.
const ImportDialog = dynamic(() => import("./ImportDialog").then((m) => m.ImportDialog));
const SearchDialog = dynamic(() => import("./SearchRun").then((m) => m.SearchDialog));
// 4 Dec (M4): the same for the reject reason dialog.
const ReasonDialog = dynamic(() => import("@/lib/ui/ReasonDialog").then((m) => m.ReasonDialog));

/** 4 Dec (M4): the Search dialog once `places` has arrived (it streams; see the page). */
function SearchDialogWithPlaces({ places, ...props }: Omit<ComponentProps<typeof SearchDialog>, "places"> & { places: Promise<PlaceOption[]> }) {
  return <SearchDialog places={use(places)} {...props} />;
}

type Meta = ShortlistMeta;

/** 21 Dec (page speed): a part of the screen that reads the meta, which streams in behind the list. Inside
 *  `Streamed`, so it shows its fallback while the meta is on its way and nothing if it fails. */
function WithMeta({ meta, children }: { meta: Promise<Meta>; children: (m: Meta) => ReactNode }) {
  return <>{children(use(meta))}</>;
}
/** 4 Dec (M14): `lib/sorting`'s orders — best match (the server's), newest posted, recently found
 *  (`firstSeen`), closing soon, company A–Z. "By urgency" went: its groups were posted-date buckets,
 *  the same order as "Newest posted"; each card still says how old it is and when it closes. */
type Sort = JobSortKey;
const SORT_KEY = "wera.jobs.sort";

/** Which facet a chip belongs to. Chips in the same group are **or**-ed, different groups are
 *  and-ed — so London + Bristol means "either", which is the only reading anyone expects.
 *  All-and was the old behaviour and made any second location chip return nothing. */
type FacetGroup = "place" | "level" | "work" | "source" | "found" | "score";

type Facet = { id: string; group: FacetGroup; label: string; count: number; test: (j: ScoredJob) => boolean };

const GROUP_LABELS: Record<FacetGroup, string> = {
  place: "Where",
  level: "Level",
  work: "Working",
  source: "Found by",
  found: "Found in",
  score: "Fit",
};

// SRCH-25 (17 Nov): searches offered in the "Found in" dropdown, newest first. A dropdown has room
// for a long list (and a search box past eight), so these only stop it growing without end.
const MAX_SEARCHES = 20;

// How many places to offer, most common first; same reasoning as MAX_SEARCHES.
const MAX_PLACES = 40;

const SOURCE_LABELS: Record<string, string> = {
  board_search: "Board search",
  email_alert: "Alerts",
  watchlist: "Watchlist",
  manual: "Pasted",
};

/** The filters this shortlist can actually offer, counted from the jobs on it.
 *
 * This was five hardcoded chips, one of which was a literal `London` — on a shortlist carrying
 * London, Bristol, Paris, Amsterdam, San Francisco and Dublin. A filter list that doesn't know
 * what it is filtering can only ever be right by luck.
 *
 * Places group on `location.city` rather than `location.raw` on purpose: the same city arrives
 * written four ways ("London", "London, UK", "London, Greater London, England, GBR"), and four
 * chips for one city is worse than none.
 */
function facetsFor(jobs: ScoredJob[]): Facet[] {
  const out: Facet[] = [];
  const tally = (key: (j: ScoredJob) => string | undefined) => {
    const counts = new Map<string, number>();
    for (const j of jobs) {
      const k = key(j);
      if (k) counts.set(k, (counts.get(k) ?? 0) + 1);
    }
    return [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  };

  // Case-insensitive (19 Nov): jobs saved before the agent spelt a city one way carried "london"
  // beside "London", and the list offered both. A chip's id and test use the case-folded key.
  for (const { key, label, count } of groupCities(jobs.map((j) => j.location.city)).slice(0, MAX_PLACES)) {
    out.push({ id: `place:${key}`, group: "place", label, count, test: (j) => cityKey(j.location.city) === key });
  }
  for (const [level, count] of tally((j) => j.seniority ?? undefined)) {
    out.push({
      id: `level:${level}`,
      group: "level",
      label: levelLabel(level),
      count,
      test: (j) => j.seniority === level,
    });
  }
  for (const [mode, count] of tally((j) => j.remote ?? undefined)) {
    out.push({ id: `work:${mode}`, group: "work", label: workLabel(mode), count, test: (j) => j.remote === mode });
  }
  for (const [channel, count] of tally((j) => j.sources[0]?.channel)) {
    out.push({
      id: `source:${channel}`,
      group: "source",
      label: SOURCE_LABELS[channel] ?? channel,
      count,
      // Any source, not just the first: a job found by two channels belongs under both.
      test: (j) => j.sources.some((s) => s.channel === channel),
    });
  }
  // SRCH-25 (17 Nov): one chip per run that found something here, newest first, so a person can
  // see what this morning's search brought apart from last week's. Newest rather than biggest:
  // the question is "what did that search find", not "which search found most".
  const runs = new Map<string, { at: string; label: string; count: number }>();
  for (const j of jobs) {
    if (!j.foundBy?.runId) continue;
    const run = runs.get(j.foundBy.runId) ?? { at: j.foundBy.at, label: foundLabel(j.foundBy), count: 0 };
    run.count += 1;
    runs.set(j.foundBy.runId, run);
  }
  for (const [runId, run] of [...runs].sort((a, b) => b[1].at.localeCompare(a[1].at)).slice(0, MAX_SEARCHES)) {
    out.push({ id: `found:${runId}`, group: "found", label: run.label, count: run.count, test: (j) => j.foundBy?.runId === runId });
  }
  // Only offered when they'd divide the list. A "Fit 8+" chip that matches everything, or
  // nothing, is a button that does nothing.
  for (const floor of [8, 6]) {
    const count = jobs.filter((j) => j.fit.total >= floor).length;
    if (count && count < jobs.length) {
      out.push({ id: `score:${floor}`, group: "score", label: `${floor}+`, count, test: (j) => j.fit.total >= floor });
    }
  }
  return out;
}

const NEW_FROM: Record<string, string> = {
  board_search: "the search",
  email_alert: "alert emails",
  watchlist: "employer feeds",
  manual: "jobs you added",
};

/** SRCH-25: "12 new from the search on 11 Nov", or "12 new since 9 Nov" when they came from more
 *  than one place. Empty when nothing is new. */
function newSummary(jobs: ScoredJob[]): string {
  const found = jobs.flatMap((j) => (j.foundBy ? [j.foundBy] : []));
  if (!found.length) return "";
  const channels = new Set(found.map((f) => f.channel));
  const dates = found.map((f) => f.at).sort();
  if (channels.size === 1) {
    return `${found.length} new from ${NEW_FROM[found[0].channel] ?? "a search"} on ${formatDate(dates[dates.length - 1])}`;
  }
  return `${found.length} new since ${formatDate(dates[0])}`;
}

export function JobsScreen({
  jobs,
  head,
  meta,
  profile,
  sites,
  places,
  cvVersion,
  today,
  possiblyClosed = 0,
  showingPossiblyClosed = false,
  learning,
}: {
  possiblyClosed?: number;
  showingPossiblyClosed?: boolean;
  /** MATCH-13's card, streamed by the page in its own `<Suspense>` (4 Dec, M4). */
  learning?: ReactNode;
  jobs: ScoredJob[];
  /** 21 Dec (page speed): what shows above the list, awaited by the page. */
  head: ShortlistHead;
  /** 21 Dec (page speed): the rest of the meta, streamed behind the list and read where it's shown (`WithMeta`). */
  meta: Promise<Meta>;
  profile: SearchProfile;
  /** 4 Dec (M4): not awaited by the page; read with `use()` by the parts that need them. */
  sites: Promise<SiteOption[]>;
  places: Promise<PlaceOption[]>;
  cvVersion: number;
  today: string;
}) {
  const router = useRouter();
  const toast = useToast();
  // Facet ids, not a closed union: they are derived from the jobs, so the set depends on what
  // this shortlist happens to hold.
  const [filters, setFilters] = useState<string[]>([]);
  const [sort, setSortState] = useState<Sort>("match");
  // 4 Dec (M14): the chosen order is remembered on this device (read after mount, so the server's
  // first paint and the client's agree). Storage can throw in a private window; it then lasts
  // until the page is left.
  useEffect(() => {
    try {
      const saved = localStorage.getItem(SORT_KEY);
      if (isJobSortKey(saved)) setSortState(saved);
    } catch {
      // Blocked storage: best match, as before.
    }
  }, []);
  const setSort = (v: Sort) => {
    setSortState(v);
    try {
      localStorage.setItem(SORT_KEY, v);
    } catch {
      // Blocked storage: the choice lasts until the page is left.
    }
  };
  const [removed, setRemoved] = useState<Set<string>>(new Set());
  const [busyId, setBusyId] = useState<string>();
  const [rejecting, setRejecting] = useState<ScoredJob>();
  const [duplicate, setDuplicate] = useState<{ job: ScoredJob; message: string }>();
  const [topN, setTopN] = useState(false);
  const [importing, setImporting] = useState(false);
  const [searching, setSearching] = useState(false);
  const [runIds, setRunIds] = useState<string[]>(head.activeRunIds);
  // The meta once it has arrived, for the one handler that reads it (`findMore`).
  const [metaNow, setMetaNow] = useState<Meta>();
  useEffect(() => {
    let live = true;
    meta.then(
      (m) => live && setMetaNow(m),
      () => {},
    );
    return () => {
      live = false;
    };
  }, [meta]);
  const [showHidden, setShowHidden] = useState(false);
  const [showAwaiting, setShowAwaiting] = useState(false);
  const [scoringMore, setScoringMore] = useState(false);
  const [rechecking, setRechecking] = useState(false);
  // SRCH-25: opened in this session. The tag goes at once; the order doesn't change until the next
  // load, because a card that jumped down the list the moment it was clicked would be worse.
  const [seen, setSeen] = useState<Set<string>>(new Set());
  const [newOnly, setNewOnly] = useState(false);

  const live = jobs.filter((j) => !removed.has(j.id));
  const fresh = (j: ScoredJob) => isNew(j) && !seen.has(j.id);
  const freshJobs = live.filter(fresh);
  // Rank is the fit position in the whole shortlist, so it stays stable under filters.
  const rankOf = useMemo(() => new Map([...live].sort((a, b) => b.fit.total - a.fit.total).map((j, i) => [j.id, i + 1])), [live]);
  const facets = useMemo(() => facetsFor(live), [live]);
  // A selected id with no facet — a place that has dropped off the shortlist — shows no chip.
  const chosenFacets = facets.filter((f) => filters.includes(f.id));
  const visible = useMemo(() => {
    // Grouped first, so chips within a group are an "either" and groups are an "and". An id with
    // no matching facet — a place that has dropped off the shortlist since it was picked — simply
    // isn't here, so a stale selection quietly stops applying instead of hiding everything.
    const chosen = new Map<FacetGroup, Facet[]>();
    for (const f of facets.filter((f) => filters.includes(f.id))) {
      chosen.set(f.group, [...(chosen.get(f.group) ?? []), f]);
    }
    // The New view is the server's answer (22 Nov): a card opened here loses its tag at once but
    // stays listed until the next load, as its place in the order does — it used to vanish the
    // moment it was clicked (`seen` was in this test), which read as the job disappearing.
    const list = live.filter((j) => (!newOnly || inNewView(j)) && [...chosen.values()].every((group) => group.some((f) => f.test(j))));
    return sortJobs(list, sort);
  }, [live, facets, filters, sort, newOnly]);
  // Lazy: the first `PAGE` cards render, then more as the end comes into view (`useProgressive`).
  const { limit, sentinel, showAll } = useProgressive(visible.length, `${sort}|${filters.join(",")}|${newOnly}`);
  // UX-03 (23 Nov): Top and Bottom, and the Home and End keys. "Bottom" renders every card first
  // (the lazy limit to all), then, once they are on the page, scrolls to the shortlist's end —
  // above the previews — and puts focus there, so Tab carries on from the last card.
  const headingRef = useRef<HTMLHeadingElement>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const [toEnd, setToEnd] = useState(0);
  const jump = (j: Jump) => {
    if (j === "bottom") {
      showAll();
      setToEnd((n) => n + 1);
      return;
    }
    window.scrollTo({ top: 0, behavior: scrollBehavior() });
    headingRef.current?.focus({ preventScroll: true });
  };
  useEffect(() => {
    if (!toEnd) return;
    const frame = requestAnimationFrame(() => {
      endRef.current?.scrollIntoView({ block: "end", behavior: scrollBehavior() });
      endRef.current?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [toEnd]);
  const top = [...visible].sort((a, b) => b.fit.total - a.fit.total).slice(0, 3);

  const markSeen = (job: ScoredJob) => {
    if (!fresh(job)) return;
    setSeen((s) => new Set(s).add(job.id));
    // Best effort: a lost request means the tag comes back on the next load, nothing worse.
    api.markSeen(job.id).catch(() => undefined);
  };

  const markAllSeen = async () => {
    try {
      await api.markAllSeen();
      setSeen((s) => new Set([...s, ...freshJobs.map((j) => j.id)]));
      setNewOnly(false);
      router.refresh();
    } catch (err) {
      toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't mark them seen." });
    }
  };

  const hide = (id: string) => setRemoved((s) => new Set(s).add(id));
  const unhideLocal = (id: string) =>
    setRemoved((s) => {
      const n = new Set(s);
      n.delete(id);
      return n;
    });

  const decide = async (job: ScoredJob, d: Decision): Promise<boolean> => {
    setBusyId(job.id);
    hide(job.id);
    try {
      const out = await api.decide(job.id, d);
      if (d.action === "approve") {
        // 6 Dec: an approve no longer stops to ask for the ad WERA couldn't find — it drafts from
        // the summary, and the pack in Review offers "Paste the full ad" to redraft.
        const from = out.descriptionStatus === "full" ? "" : " from the ad's summary";
        toast({ tone: "ok", message: `Approved ${job.title}. Drafting your pack${from}…`, action: { label: "View", onClick: () => router.push("/review") } });
      } else if (d.action === "snooze") {
        const until = new Date(Date.now() + (d.days ?? 1) * 864e5).toISOString();
        toast({ tone: "ok", message: `Snoozed ${job.company} until ${formatDate(until, { weekday: "short", day: "numeric", month: "short" })}.` });
      } else {
        toast({ tone: "ok", message: `Rejected ${job.title} at ${job.company}.` });
      }
      router.refresh();
      return true;
    } catch (err) {
      unhideLocal(job.id);
      if (err instanceof ApiRequestError && err.code === "DUPLICATE_APPLICATION") {
        setDuplicate({ job, message: err.message });
      } else {
        toast({ tone: "error", message: err instanceof Error ? err.message : "That didn't work." });
      }
      return false;
    } finally {
      setBusyId(undefined);
    }
  };

  const approveTop = async () => {
    setTopN(false);
    let ok = 0;
    for (const job of top) {
      setBusyId(job.id);
      hide(job.id);
      try {
        await api.decide(job.id, { action: "approve" });
        ok++;
      } catch (err) {
        unhideLocal(job.id);
        toast({ tone: "attention", message: `${job.company}: ${err instanceof Error ? err.message : "not approved"}` });
      }
    }
    setBusyId(undefined);
    if (ok) toast({ tone: "ok", message: `Approved ${ok} ${ok === 1 ? "job" : "jobs"}. Drafting packs…`, action: { label: "View", onClick: () => router.push("/review") } });
    router.refresh();
  };

  const startSearch = async (channels: IntakeChannel[]) => {
    try {
      const { runIds: ids } = await api.startRun(channels);
      setRunIds(ids);
      setSearching(false);
    } catch (err) {
      toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't start the search." });
    }
  };

  // SRCH-13: ask which postings are still there. Minutes of HTTP in the background, so this
  // reports that it started and the result shows up on the next load — a sweep nobody can see
  // running is still better than a page held open for it.
  const recheckJobs = async () => {
    setRechecking(true);
    try {
      await api.recheck();
      toast({ tone: "ok", message: "Checking which postings are still open. Closed ones leave the list as they're found." });
    } catch (err) {
      toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't start the check." });
    } finally {
      setRechecking(false);
    }
  };

  // SRCH-26: a search stops at 8–12 and leaves the rest. This brings the next 8–12: jobs already
  // saved but not scored first, then the postings the search queued, then searches it hadn't sent.
  const findMore = async () => {
    setScoringMore(true);
    try {
      const { runIds: ids } = await api.scoreMore();
      setRunIds(ids);
    } catch (err) {
      // SRCH-26: every search sent and nothing waiting. The near misses are the next place to
      // look, so the hidden list opens on them rather than leaving the person to find it.
      if (err instanceof ApiRequestError && err.code === "SEARCH_USED_UP" && (metaNow?.nearMisses ?? 0) > 0) setShowHidden(true);
      toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't find more jobs." });
    } finally {
      setScoringMore(false);
    }
  };

  // CV-08 (18 Nov): after a CV edit the review list is re-scored at once; the rest of the board
  // waits for the person to ask, because it may be most of the day's scoring limit.
  const [rescoring, setRescoring] = useState(false);
  const rescoreBoard = async () => {
    setRescoring(true);
    try {
      const { runIds: ids } = await api.rescoreBoard();
      setRunIds(ids);
    } catch (err) {
      toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't start re-scoring." });
    } finally {
      setRescoring(false);
    }
  };

  const onRunsFinished = (runs: IntakeRun[]) => {
    const added = runs.reduce((n, r) => n + (r.status === "succeeded" ? r.newJobs : 0), 0);
    const cancelled = runs.some((r) => r.status === "cancelled");
    // 23 Nov: previews read in bulk say what they came to — "Read 10: 7 added to your list, …".
    const reading = runs.find((r) => r.channel === "read_previews");
    if (reading && !cancelled) {
      toast({
        tone: reading.status === "succeeded" ? "ok" : "attention",
        message: reading.previews ? previewReadMessage(reading.previews, reading.errors) : (reading.errors[0]?.message ?? "Reading the previews stopped."),
      });
    } else if (runs.length) {
      toast({
        tone: "ok",
        message: cancelled ? "Search cancelled. Anything already found was kept." : added ? `Search finished: ${added} new ${added === 1 ? "job" : "jobs"} added.` : "Search finished: nothing new since the last run.",
      });
    }
    router.refresh();
    setTimeout(() => setRunIds([]), 2500);
  };


  // `@container`: this screen lays itself out by the width it has, not the window's. At 1024px
  // the sidebar arrives and leaves the content narrower (656px) than a 768px tablet's (688px), so
  // rows keyed to `lg:` switched on exactly when there was less room for them — the filter chips
  // ran under the sort switch.
  return (
    <div className="@container mx-auto max-w-[1080px]">
      <header className="flex flex-col gap-5 @3xl:flex-row @3xl:items-end @3xl:justify-between @3xl:gap-8">
        <div className="min-w-0 flex-1">
          <Pill tone="green">Ready for you to review</Pill>
          <h1 ref={headingRef} tabIndex={-1} className="mt-3 text-[34px] leading-[1.05] font-bold tracking-[-0.025em] outline-none sm:text-display">
            Today&apos;s shortlist
          </h1>
          <p className="mt-2 text-small text-ink-2">
            {today} · {shortlistSummary(live)}
          </p>
          {freshJobs.length ? (
            <p className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-small">
              <span className="font-semibold text-forest-900">{newSummary(freshJobs)}</span>
              <button
                type="button"
                onClick={markAllSeen}
                className="font-semibold text-forest-700 underline underline-offset-2 hover:text-forest-900 pointer-coarse:-my-3 pointer-coarse:py-3"
              >
                Mark all seen
              </button>
            </p>
          ) : null}
        </div>
        <div className="flex shrink-0 gap-2">
          <Button variant="secondary" onClick={() => setSearching(true)} disabled={runIds.length > 0}>
            Search now
          </Button>
          <Button onClick={() => setTopN(true)} disabled={top.length === 0}>
            Approve top {top.length || 3}
          </Button>
        </div>
      </header>

      <div className="mt-6 flex flex-col gap-4">
        {/* `onBatch` is what makes the first eight readable while the next eight are still being
            scored. Without it the shortlist only changed when the whole run finished, so a
            search produced nothing to look at for its first several minutes. */}
        {runIds.length ? <RunPanel runIds={runIds} onFinished={onRunsFinished} onBatch={() => router.refresh()} /> : null}
        <Streamed failed={null}>
          <WithMeta meta={meta}>
            {(m) =>
              m.staleScores > 0 && !runIds.length ? (
                <Card tone="amber" className="flex flex-wrap items-center justify-between gap-3 p-4">
                  <p className="text-small text-ink">
                    Your CV changed. The jobs you&apos;re applying to have been re-scored;{" "}
                    <strong>
                      {m.staleScores} other {m.staleScores === 1 ? "job" : "jobs"} on the board
                    </strong>{" "}
                    still {m.staleScores === 1 ? "has a score" : "have scores"} from before.
                  </p>
                  <Button variant="secondary" onClick={rescoreBoard} busy={rescoring}>
                    Re-score {m.staleScores === 1 ? "it" : `the other ${m.staleScores}`}
                  </Button>
                </Card>
              ) : null
            }
          </WithMeta>
        </Streamed>
        <ProfileCard profile={profile} channels={head.channels} sites={sites} places={places} cvVersion={cvVersion} onPasteJob={() => setImporting(true)} />
        {learning}
        {/* LIFE-03: jobs nothing has shown open for a week wait here, off the main list. */}
        {showingPossiblyClosed ? (
          <p className="text-small text-ink-2">
            Showing jobs nothing has confirmed open in a week — opening one checks it.{" "}
            <Link href="/jobs" className="font-semibold text-forest-700 underline underline-offset-2 hover:text-forest-900">
              Back to the shortlist
            </Link>
          </p>
        ) : possiblyClosed > 0 ? (
          <p className="text-small text-ink-2">
            {possiblyClosed} job{possiblyClosed === 1 ? "" : "s"} not confirmed open in a week {possiblyClosed === 1 ? "is" : "are"} left off this list.{" "}
            <Link href="/jobs?show=possibly-closed" className="font-semibold text-forest-700 underline underline-offset-2 hover:text-forest-900">
              Show possibly closed
            </Link>
          </p>
        ) : null}
      </div>

      {/* One quiet toolbar instead of a stack of chip rows: a dropdown per filter group (each option
          with its count, so it's a decision before a click) and sort as a switch. The row wraps at
          every width and never scrolls — a popover under a button would be clipped by a scrolling
          row — and the sort switch sits beside it only once both fit (from @6xl; below that it stacks
          under the filters, which then have the full width and sit on one row). What is chosen is
          repeated underneath as removable chips, so a filter set in a closed dropdown is still in sight. */}
      <div className="mt-12 flex flex-col gap-3 border-b border-line pb-4">
        <div className="flex flex-col gap-3 @6xl:flex-row @6xl:items-start @6xl:justify-between @6xl:gap-6">
          <div className="flex min-w-0 flex-wrap items-center gap-1.5 @6xl:flex-1" role="group" aria-label="Filter jobs">
            <FilterChip
              active={filters.length === 0 && !newOnly}
              onClick={() => {
                setFilters([]);
                setNewOnly(false);
              }}
            >
              All <Count>{live.length}</Count>
            </FilterChip>
            {freshJobs.length ? (
              <FilterChip active={newOnly} onClick={() => setNewOnly((n) => !n)}>
                New <Count>{freshJobs.length}</Count>
              </FilterChip>
            ) : null}
            {(Object.keys(GROUP_LABELS) as FacetGroup[]).map((group) => {
              const options = facets.filter((f) => f.group === group);
              if (options.length < 2) return null; // one option filters nothing out
              return (
                <FilterMenu
                  key={group}
                  group={GROUP_LABELS[group]}
                  options={options}
                  selected={options.filter((f) => filters.includes(f.id)).map((f) => f.id)}
                  onToggle={(id) => setFilters((fs) => (fs.includes(id) ? fs.filter((x) => x !== id) : [...fs, id]))}
                  onClear={() => setFilters((fs) => fs.filter((id) => !options.some((f) => f.id === id)))}
                />
              );
            })}
          </div>
          <SortSwitch value={sort} options={JOB_SORTS} onChange={setSort} />
        </div>
        {chosenFacets.length ? (
          <div className="flex flex-wrap items-center gap-1.5">
            {chosenFacets.map((f) => (
              <span key={f.id} className="inline-flex min-h-9 items-center gap-1 border border-forest-700 bg-accent pl-3 text-[13px] font-semibold text-white pointer-coarse:min-h-11">
                {GROUP_LABELS[f.group]}: {f.label}
                <button
                  type="button"
                  aria-label={`Remove ${GROUP_LABELS[f.group]}: ${f.label}`}
                  onClick={() => setFilters((fs) => fs.filter((x) => x !== f.id))}
                  className="inline-flex size-9 items-center justify-center hover:bg-white/15 pointer-coarse:size-11"
                >
                  <svg className="size-3.5" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                    <path d="m4 4 8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                  </svg>
                </button>
              </span>
            ))}
            <button
              type="button"
              onClick={() => setFilters([])}
              className="min-h-9 px-2 text-[13px] font-semibold text-forest-700 hover:underline pointer-coarse:min-h-11"
            >
              Clear all
            </button>
          </div>
        ) : null}
      </div>

      <section aria-label="Shortlisted jobs" className="mt-4 flex flex-col gap-4">
        {visible.slice(0, limit).map((job) => (
          <JobCard
            key={job.id}
            job={job}
            rank={rankOf.get(job.id) ?? 0}
            isNew={fresh(job)}
            busy={busyId === job.id}
            onOpen={() => markSeen(job)}
            onApprove={() => decide(job, { action: "approve" })}
            onSnooze={(days) => decide(job, { action: "snooze", days })}
            onReject={() => setRejecting(job)}
          />
        ))}
        {limit < visible.length ? (
          <div ref={sentinel} role="status" className="h-24 animate-pulse border-2 border-edge bg-surface" aria-label="Loading more jobs" />
        ) : null}
        {/* UX-03: where "Bottom" and End land; `scroll-mb` keeps the last card clear of the control. */}
        <div ref={endRef} tabIndex={-1} className="scroll-mb-48 outline-none">
          <span className="sr-only">
            End of the shortlist: {visible.length} {visible.length === 1 ? "job" : "jobs"}.
          </span>
        </div>
        <Streamed fallback={null} failed={null}>
          <WithMeta meta={meta}>
            {(m) =>
              live.length > 0 ? (
                <div className="flex flex-wrap items-center justify-center gap-x-4 gap-y-2 py-2">
                  <Button variant="secondary" onClick={findMore} busy={scoringMore} disabled={runIds.length > 0}>
                    Find up to {m.findMoreSize} more
                  </Button>
                  <span className="text-small text-ink-2">
                    Waiting jobs first, then what your last search queued, then new searches{m.previewsTotal > 0 ? ", then the best jobs not read yet" : ""}.
                  </span>
                </div>
              ) : null
            }
          </WithMeta>
        </Streamed>
        {/* An empty list says why once the meta is here (jobs waiting to be scored, or all caught up);
            until then it says nothing it might have to take back. */}
        <Streamed
          failed={null}
          fallback={
            visible.length === 0 && !live.length ? (
              <Card className="px-6 py-10 text-center" role="status">
                <p className="text-ink-2">Checking what&apos;s waiting…</p>
              </Card>
            ) : null
          }
        >
          <WithMeta meta={meta}>
            {(m) =>
              visible.length === 0 ? (
                <Card className="px-6 py-10 text-center">
                  {/* 18 Nov: "all caught up" over sixteen jobs waiting on the scoring limit was untrue. */}
                  <p className="text-h2">
                    {live.length
                      ? "No jobs match these filters"
                      : m.awaitingScore > 0
                        ? `${m.awaitingScore} ${m.awaitingScore === 1 ? "job is" : "jobs are"} waiting to be scored`
                        : "You're all caught up"}
                  </p>
                  <p className="mx-auto mt-2 max-w-md text-ink-2">
                    {live.length
                      ? "Clear a filter to see the rest of today's shortlist."
                      : m.awaitingScore > 0
                        ? (m.scoreCapMessage ?? "Find more scores them before it searches.")
                        : "Every job on today's shortlist has a decision. Run a search, or check the packs waiting for you in Review."}
                  </p>
                  <div className="mt-5 flex justify-center gap-2">
                    {live.length ? (
                      <Button
                        variant="secondary"
                        onClick={() => {
                          setFilters([]);
                          setNewOnly(false);
                        }}
                      >
                        Clear filters
                      </Button>
                    ) : m.awaitingScore > 0 ? (
                      <>
                        {m.scoreCapMessage ? (
                          <Button variant="secondary" onClick={() => router.push("/settings")}>
                            Daily limit in Settings
                          </Button>
                        ) : null}
                        <Button onClick={findMore} busy={scoringMore} disabled={runIds.length > 0 || Boolean(m.scoreCapMessage)}>
                          Score them now
                        </Button>
                      </>
                    ) : (
                      <>
                        <Button variant="secondary" onClick={() => setSearching(true)}>
                          Search now
                        </Button>
                        <Button onClick={() => router.push("/review")}>Go to Review</Button>
                      </>
                    )}
                  </div>
                </Card>
              ) : null
            }
          </WithMeta>
        </Streamed>
      </section>

      {/* 21 Nov: leads kept rather than read, below the scored jobs and collapsed — not the
          shortlist, and nothing here has a score. */}
      {/* 23 Nov: and while only outside-places previews are left with them switched off, so the
          switch that brings them back is still there. */}
      <Streamed fallback={null} failed={null}>
        <WithMeta meta={meta}>
          {(m) =>
            m.previewsTotal > 0 || m.previewsOutside > 0 ? (
              <PreviewsSection
                previews={m.previews}
                total={m.previewsTotal}
                outside={m.previewsOutside}
                showOutside={m.showPreviewsOutsidePlaces}
                cutoffs={m.previewCutoffs}
                running={runIds.length > 0}
                onRunStarted={setRunIds}
              />
            ) : null
          }
        </WithMeta>
      </Streamed>

      <footer className="mt-6 space-y-3 text-small text-ink-2">
        <p>
          Scores come from the job description and your master CV. The total is weighted in code; you can change the weights in{" "}
          <Link href="/settings#weights" className="font-semibold text-forest-700 underline underline-offset-2">
            Settings
          </Link>
          .
        </p>
        <Streamed failed={null}>
          <WithMeta meta={meta}>
            {(m) => (
              <>
                <p>
                  {m.snoozed} snoozed · {m.rejected} rejected ·{" "}
                  <button type="button" onClick={() => setShowHidden((s) => !s)} aria-expanded={showHidden} className="font-semibold text-forest-700 underline underline-offset-2">
                    {m.hiddenTotal} hidden by your profile
                  </button>
                  {m.nearMisses > 0 ? <> ({m.nearMisses} close to your titles, listed first)</> : null}
                  {" · "}
                  {/* SRCH-13. Free — employers' own feeds, plain HTTP and a headless browser for the
                      boards that render their closure in JavaScript — so there is nothing to confirm
                      before running it. It also runs on startup when it is due, which is the fix for it
                      having been scheduled for 07:00 on a process nobody leaves running. */}
                  <button
                    type="button"
                    onClick={recheckJobs}
                    disabled={rechecking}
                    className="font-semibold text-forest-700 underline underline-offset-2 disabled:text-ink-2 disabled:no-underline"
                  >
                    {rechecking ? "Checking…" : "Check which are still open"}
                  </button>
                </p>
                {/* MATCH-05 caps scoring per day, so a big first run leaves jobs queued. This used to be
                    the count and nothing else, which made a job WERA had found and kept invisible until
                    something scored it. They are listed now: a queued job is still a job you can read. */}
                {m.awaitingScore > 0 ? (
                  <p>
                    <button
                      type="button"
                      onClick={() => setShowAwaiting((s) => !s)}
                      aria-expanded={showAwaiting}
                      className="font-semibold text-forest-700 underline underline-offset-2"
                    >
                      {m.awaitingScore} more {m.awaitingScore === 1 ? "job is" : "jobs are"} waiting to be scored
                    </button>{" "}
                    — best match first. &ldquo;Find more&rdquo; scores these before it searches.
                  </p>
                ) : null}
                {showAwaiting ? (
                  <ul className="space-y-2">
                    {m.awaiting.map((j) => (
                      <li key={j.id} className="flex flex-wrap items-center justify-between gap-3 border-2 border-edge bg-surface px-4 py-2.5">
                        {/* No score ring, for the same reason the hidden list has none: nothing has
                            judged this job yet, and a zero would read as a verdict rather than a queue
                            position. */}
                        <span>
                          <span className="block font-semibold text-ink">
                            {j.title} · {j.company}
                          </span>
                          <span>
                            {/* 4 Dec (M12): a long list of countries, short, with the person's own first. */}
                            <span title={locationTitle(j)}>{formatLocation(j, { home: profile.countries[0] })}</span> · {formatPostedAge(j)} · not scored yet
                          </span>
                        </span>
                        {j.applyUrl ? (
                          <a
                            href={j.applyUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="font-semibold text-forest-700 underline underline-offset-2"
                          >
                            Read the posting
                          </a>
                        ) : null}
                      </li>
                    ))}
                    {m.awaitingScore > m.awaiting.length ? (
                      <li className="px-4 text-small text-ink-2">
                        Showing {m.awaiting.length} of {m.awaitingScore}.
                      </li>
                    ) : null}
                  </ul>
                ) : null}
                {showHidden ? (
                  <ul className="space-y-2">
                    {m.hidden.map((j) => (
                      <li key={j.id} className="flex flex-wrap items-center justify-between gap-3 border-2 border-edge bg-surface px-4 py-2.5">
                        {/* No score ring: these were filtered before any model call (MATCH-01), so
                            there is no fit to show. The ring used to render `fit.total` next to the
                            words "Filtered before any model call", which was a score nothing produced. */}
                        <span>
                          <span className="block font-semibold text-ink">
                            {j.title} · {j.company}
                          </span>
                          <span>{j.hiddenReason}. Filtered before any model call.</span>
                        </span>
                        <Button
                          variant="secondary"
                          onClick={async () => {
                            try {
                              await api.decide(j.id, { action: "unhide" });
                              toast({ tone: "ok", message: `${j.title} is back on your shortlist.` });
                              router.refresh();
                            } catch (err) {
                              toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't unhide." });
                            }
                          }}
                        >
                          Unhide
                        </Button>
                      </li>
                    ))}
                  </ul>
                ) : null}
              </>
            )}
          </WithMeta>
        </Streamed>
      </footer>

      <ScrollJump total={visible.length} rendered={Math.min(limit, visible.length)} endRef={endRef} onJump={jump} />

      {importing ? <ImportDialog onClose={() => setImporting(false)} /> : null}
      {searching ? (
        <Streamed
          failed={
            <DialogError title="Couldn't open the search" onClose={() => setSearching(false)}>
              WERA couldn&apos;t load the places to search. Reload the page to try again.
            </DialogError>
          }
        >
          <SearchDialogWithPlaces profile={profile} places={places} onClose={() => setSearching(false)} onStart={startSearch} />
        </Streamed>
      ) : null}
      {rejecting ? (
        <ReasonDialog
          title={`Reject ${rejecting.title}?`}
          action="Reject"
          onClose={() => setRejecting(undefined)}
          onConfirm={(reasonCode, reason) => (setRejecting(undefined), decide(rejecting, { action: "reject", reasonCode, reason }))}
        />
      ) : null}

      <Dialog
        open={topN}
        onClose={() => setTopN(false)}
        title={`Approve the top ${top.length}?`}
        description="WERA drafts a tailored CV, cover letter and ATS report for each. You review every pack before anything is used."
        footer={
          <>
            <Button variant="secondary" onClick={() => setTopN(false)}>
              Cancel
            </Button>
            <Button onClick={approveTop}>Approve {top.length}</Button>
          </>
        }
      >
        <ol className="space-y-2">
          {top.map((j) => (
            <li key={j.id} className="flex items-center gap-3">
              <ScoreRing score={j.fit.total} roughOnly={j.fit.roughOnly} size="sm" />
              <span>
                <span className="block font-semibold">{j.title}</span>
                <span className="text-small text-ink-2">{j.company}</span>
              </span>
            </li>
          ))}
        </ol>
        {filters.length ? <p className="mt-4 text-small text-ink-2">Only jobs that match your current filters are included.</p> : null}
      </Dialog>

      <Dialog
        open={!!duplicate}
        onClose={() => setDuplicate(undefined)}
        size="sm"
        title="You've applied for this before"
        description={duplicate?.message}
        footer={
          <>
            <Button variant="secondary" onClick={() => setDuplicate(undefined)}>
              Don&apos;t approve
            </Button>
            <Button
              onClick={() => {
                const job = duplicate!.job;
                setDuplicate(undefined);
                decide(job, { action: "approve", force: true });
              }}
            >
              Approve anyway
            </Button>
          </>
        }
      >
        <p className="text-[15px]">
          A second application to the same company for the same title within 90 days is usually noticed. Check the{" "}
          <Link href="/tracker" className="font-semibold text-forest-700 underline underline-offset-2">
            tracker
          </Link>{" "}
          first.
        </p>
      </Dialog>
    </div>
  );
}

function Count({ children }: { children: React.ReactNode }) {
  // 15 Dec (M46): no opacity: at 70% the count failed contrast on the tabs (axe).
  return <span className="font-normal tabular-nums">{children}</span>;
}

// Twelve cards first, then twelve more as the end of the list comes into view: a long shortlist
// paints at once instead of laying out every card before the first is visible.
const PAGE = 12;

/** UX-03: an instant jump for people who ask for less motion, a glide otherwise. */
const scrollBehavior = (): ScrollBehavior => (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth");

function useProgressive(total: number, resetKey: string) {
  const [limit, setLimit] = useState(PAGE);
  // 20 Dec: a callback ref, so the observer follows whichever sentinel node is mounted.
  const [el, sentinel] = useState<HTMLDivElement | null>(null);
  useEffect(() => setLimit(PAGE), [resetKey]);
  useEffect(() => {
    if (!el || limit >= total) return;
    const io = new IntersectionObserver((entries) => entries[0]?.isIntersecting && setLimit((n) => n + PAGE), { rootMargin: "600px" });
    io.observe(el);
    return () => io.disconnect();
  }, [el, limit, total]);
  // UX-03: "Bottom" and End render every card; a new sort or filter starts lazy again.
  const showAll = () => setLimit(Infinity);
  return { limit, sentinel, showAll };
}

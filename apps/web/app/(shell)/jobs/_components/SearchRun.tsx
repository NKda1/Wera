"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { ApiRequestError, api, type Estimate } from "@/lib/api";
import { formatTime, previewReadMessage } from "@/lib/format";
import type { IntakeChannel, IntakeRun, PlaceOption, RunPhase, SearchChannel, SearchProfile } from "@/lib/types";
import { Button, Spinner } from "@/lib/ui/Button";
import { Card } from "@/lib/ui/Card";
import { Dialog } from "@/lib/ui/Dialog";
import { Checkbox } from "@/lib/ui/Field";
import { ProgressBar, ProgressSteps, type StepState } from "@/lib/ui/ProgressSteps";
import { useToast } from "@/lib/ui/Toast";
import { CityScope, savedMessage, WhereFields, whereSummary } from "./WhereFields";

// Keyed on the wide type, because `RunPanel` has to name a re-score run as well as a channel.
const NAMES: Record<IntakeChannel, string> = {
  board_search: "Board search",
  email_alert: "Alert inbox",
  watchlist: "ATS watchlist",
  rescore: "Re-scoring your shortlist",
  score_more: "Scoring more jobs",
  read_previews: "Reading previews",
};

/** UX-01: what each stage is called, in words someone can act on.
 *
 * Every one of these was already a step in the intake graph; none of them had a name the person
 * could see, because `phase` had three values and "searching" stood for all of the fetching. */
const PHASE_LABELS: Record<RunPhase, string> = {
  queued: "Starting",
  discovering: "Finding boards",
  planning: "Planning searches",
  apis: "Asking job APIs",
  harvesting: "Reading postings",
  searching: "Searching Google",
  scraping: "Reading pages",
  feeds: "Checking feeds",
  reading: "Reading alerts",
  collapsing: "Merging duplicates",
  filtering: "Filtering",
  scoring: "Scoring",
  closing: "Checking still open",
  done: "Done",
};

/** The unit `done`/`total` are counted in, per stage. They change meaning with the phase —
 *  queries while searching, pages while scraping, jobs while scoring — and labelling them all
 *  "queries" is what left the old panel reading "22 / 22 queries" through the scrape loop. */
const PHASE_UNITS: Partial<Record<RunPhase, string>> = {
  apis: "searches",
  searching: "searches",
  harvesting: "jobs found",
  scraping: "pages",
  feeds: "employers",
  scoring: "jobs",
};

/** Which stages each kind of run actually passes through, in order. `discovering` is added by
 *  `stepsFor` only while it is happening, because it is weekly and most runs skip it. */
const STEPS: Record<IntakeChannel, RunPhase[]> = {
  // SRCH-20: plan, search, read, score — and read and score again until 8–12 are found.
  board_search: ["planning", "apis", "searching", "harvesting", "scoring", "closing"],
  email_alert: ["reading", "collapsing", "filtering", "scoring", "closing"],
  watchlist: ["feeds", "collapsing", "filtering", "scoring", "closing"],
  rescore: ["scoring"],
  score_more: ["scoring", "planning", "searching", "harvesting"],
  // 23 Nov: previews the person asked to read — each round read, then scored.
  read_previews: ["harvesting", "scoring"],
};

type Where = Pick<SearchProfile, "countries" | "locations" | "remote" | "cityScope">;

const whereOf = (p: SearchProfile): Where => ({
  countries: p.countries,
  locations: p.locations,
  remote: p.remote,
  cityScope: p.cityScope,
});

/** PRF-05: show what a search will cost before it runs — and, first, where it will look (16 Nov). */
export function SearchDialog({
  profile,
  places,
  onClose,
  onStart,
}: {
  profile: SearchProfile;
  places: PlaceOption[];
  onClose: () => void;
  onStart: (channels: SearchChannel[]) => Promise<void>;
}) {
  const router = useRouter();
  const toast = useToast();
  const enabled: Record<SearchChannel, boolean> = {
    board_search: profile.channels.boardSearch,
    email_alert: profile.channels.inbox,
    watchlist: profile.channels.watchlist,
  };
  const [chosen, setChosen] = useState<SearchChannel[]>((Object.keys(enabled) as SearchChannel[]).filter((c) => enabled[c]));
  const [est, setEst] = useState<Estimate>();
  const [busy, setBusy] = useState(false);
  // Where, picked here before the search. Saved before it runs, so the estimate and the search
  // both read what is shown; `saves` re-reads the estimate after each save.
  const [base, setBase] = useState<SearchProfile>(profile);
  const [where, setWhere] = useState<Where>(whereOf(profile));
  const [editing, setEditing] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saves, setSaves] = useState(0);
  const changed = JSON.stringify(where) !== JSON.stringify(whereOf(base));

  useEffect(() => {
    let live = true;
    api.estimate(chosen).then((e) => live && setEst(e), () => undefined);
    return () => {
      live = false;
    };
  }, [chosen, saves]);

  const toggle = (c: SearchChannel, on: boolean) => setChosen((cs) => (on ? [...cs, c] : cs.filter((x) => x !== c)));

  /** Save "where" if it changed. False when it couldn't be saved, so the search doesn't run. */
  const saveWhere = async (): Promise<boolean> => {
    if (!changed) return true;
    setErrors({});
    try {
      const saved = await api.putProfile({ ...base, ...where });
      setBase(saved);
      setSaves((n) => n + 1);
      toast({ tone: "ok", message: savedMessage(saved) });
      router.refresh();
      return true;
    } catch (err) {
      if (err instanceof ApiRequestError && err.fields) {
        setErrors(err.fields);
        setEditing(true);
      } else toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't save where to search." });
      return false;
    }
  };

  return (
    <Dialog
      open
      onClose={onClose}
      title="Search now"
      description="Runs your search profile across the channels you pick, then scores new jobs against your master CV."
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button
            disabled={!chosen.length}
            busy={busy}
            onClick={async () => {
              setBusy(true);
              if (await saveWhere()) await onStart(chosen);
              setBusy(false);
            }}
          >
            Run search
          </Button>
        </>
      }
    >
      <section aria-labelledby="search-where" className="mb-4 border-b border-line pb-4">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p id="search-where" className="text-[14px] font-semibold">
              Where
            </p>
            <p className="text-small text-ink-2">{whereSummary(where, places)}</p>
          </div>
          <Button variant="secondary" onClick={() => setEditing((e) => !e)} aria-expanded={editing}>
            {editing ? "Done" : "Change"}
          </Button>
        </div>
        <div className="mt-3">
          {editing ? (
            <WhereFields value={where} onChange={(next) => setWhere((w) => ({ ...w, ...next }))} places={places} errors={errors} />
          ) : where.locations.length ? (
            <CityScope value={where.cityScope} onChange={(cityScope) => setWhere((w) => ({ ...w, cityScope }))} />
          ) : null}
        </div>
        {changed ? <p className="mt-2 text-small text-ink-2">Saved when the search starts. Jobs already found follow it.</p> : null}
      </section>
      <fieldset>
        <legend className="sr-only">Channels</legend>
        <Checkbox
          label="Board search"
          disabled={!enabled.board_search}
          checked={chosen.includes("board_search")}
          onChange={(e) => toggle("board_search", e.target.checked)}
          description={
            enabled.board_search
              ? `${est?.queries ?? "…"} Google searches to start · 8–12 jobs · up to ${est?.credits ?? "…"} Firecrawl credits for postings no free reader can open`
              : "Off in your search profile"
          }
        />
        <Checkbox
          label="Alert inbox"
          disabled={!enabled.email_alert}
          checked={chosen.includes("email_alert")}
          onChange={(e) => toggle("email_alert", e.target.checked)}
          description={enabled.email_alert ? "Read-only check of new alert emails · no credits" : "Off in your search profile"}
        />
        <Checkbox
          label="ATS watchlist"
          disabled={!enabled.watchlist}
          checked={chosen.includes("watchlist")}
          onChange={(e) => toggle("watchlist", e.target.checked)}
          description={enabled.watchlist ? `${est?.companies || 32} companies · free public APIs` : "Off in your search profile"}
        />
      </fieldset>
      <p className="mt-4 rounded-control bg-mint-50 px-3.5 py-2.5 text-small text-ink-2">
        {est?.demo
          ? "Demo mode: results come from recorded searches and nothing is spent."
          : `Scoring new jobs costs about $${(est?.usd ?? 0).toFixed(2)} in model calls.`}
      </p>
    </Dialog>
  );
}

/** UX-01: live progress for each channel, with Cancel. */
export function RunPanel({
  runIds,
  onFinished,
  onBatch,
}: {
  runIds: string[];
  onFinished: (runs: IntakeRun[]) => void;
  /** MATCH-05: a batch of scores has landed, so the shortlist is worth re-reading. */
  onBatch?: () => void;
}) {
  const [runs, setRuns] = useState<IntakeRun[]>([]);
  const finished = useRef(false);
  const onDone = useRef(onFinished);
  onDone.current = onFinished;
  const onBatchRef = useRef(onBatch);
  onBatchRef.current = onBatch;
  // How many whole batches have been shown. Scoring reports after every job, and refreshing the
  // page every eleven seconds would be worse than not refreshing at all — so the list is re-read
  // when a batch boundary is crossed, which is the point at which there is something new to see.
  const batches = useRef(0);

  useEffect(() => {
    finished.current = false;
    batches.current = 0;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const next = await Promise.all(runIds.map((id) => api.getRun(id)));
        setRuns(next);
        const done = batchesDone(next);
        if (done > batches.current) {
          batches.current = done;
          onBatchRef.current?.();
        }
        if (next.every((r) => r.status !== "running" && r.status !== "queued")) {
          if (!finished.current) {
            finished.current = true;
            onDone.current(next);
          }
          return;
        }
      } catch {
        // A restarted demo server forgets runs; stop quietly.
        if (!finished.current) {
          finished.current = true;
          onDone.current([]);
        }
        return;
      }
      // 1.5 s: a run's phases last seconds, and each poll is a request the agent answers while
      // the run itself is busy on its threads (the 14 Nov freezes).
      timer = setTimeout(poll, 1500);
    };
    poll();
    return () => clearTimeout(timer);
  }, [runIds]);

  const running = runs.some((r) => r.status === "running");

  return (
    <Card className="animate-fade-in p-5 sm:p-6" aria-live="polite" aria-labelledby="run-title">
      <div className="flex items-center justify-between gap-4">
        <h2 id="run-title" className="flex items-center gap-2 text-[18px] font-bold">
          {running ? <Spinner className="text-forest-700" /> : null}
          {running ? "Running your search…" : "Search finished"}
        </h2>
        {running ? (
          <Button variant="secondary" onClick={() => Promise.all(runs.filter((r) => r.status === "running").map((r) => api.cancelRun(r.id)))}>
            Cancel
          </Button>
        ) : null}
      </div>
      {/* One row per channel rather than three columns: a stage checklist needs the width, and
          a percentage with no named stage beside it was the original complaint. */}
      <ul className="mt-4 flex flex-col gap-5">
        {runs.map((r) => (
          <li key={r.id}>
            <div className="mb-1.5 flex items-baseline justify-between gap-2 text-small">
              <span className="font-semibold">{NAMES[r.channel]}</span>
              <span className="text-ink-2">{runStatus(r)}</span>
            </div>
            <ProgressBar value={r.progress} label={`${NAMES[r.channel]} progress`} />
            {r.status === "running" ? (
              <>
                <ProgressSteps className="mt-2.5" steps={stepsFor(r)} />
                {/* The noun. `phase` is an enum and has to stand for twenty queries or forty
                    jobs, so without this the active step stops changing for minutes at a time —
                    which reads as a hung process however much the bar moves. */}
                {r.detail ? <p className="mt-1.5 text-small text-ink-2">{r.detail}</p> : null}
              </>
            ) : null}
            <RunLog run={r} />
          </li>
        ))}
      </ul>
    </Card>
  );
}

/** How many whole batches of scoring have finished across these runs.
 *
 * Scoring is shared, so the runs report the same `done` — the maximum is the run's progress, not
 * the sum. Zero until the first batch completes, which is what stops the shortlist being
 * re-read before there is anything new on it. */
function batchesDone(runs: IntakeRun[]): number {
  return runs.reduce((most, r) => {
    const size = r.batchSize || 0;
    return size > 0 ? Math.max(most, Math.floor(r.done / size)) : most;
  }, 0);
}

/** The stages this run passes through, in order, with where it has got to.
 *
 * Taken from the channel rather than from `PHASE_ORDER` wholesale, because which stages apply
 * depends on what the run is: a board search scrapes pages, a watchlist reads feeds, a re-score
 * does neither. Showing a stage that will never happen is as misleading as showing none.
 */
function stepsFor(r: IntakeRun): { label: string; state: StepState; detail?: string }[] {
  const phases = STEPS[r.channel];
  // `discovering` is weekly (ATS-05) and most runs skip it, so it appears only while it is
  // actually happening — never as a pending step that may never arrive.
  const ordered = r.phase === "discovering" ? (["discovering", ...phases] as RunPhase[]) : phases;
  const at = ordered.indexOf(r.phase);
  return ordered.map((phase, i) => ({
    label: PHASE_LABELS[phase],
    // A phase WERA has moved past is done; the one it is in is active. An unknown phase (`at`
    // of -1) leaves everything "todo", which is the honest reading of "we don't know yet".
    state: at < 0 ? "todo" : i < at ? "done" : i === at ? "active" : "todo",
    detail: i === at ? countFor(r) : undefined,
  }));
}

/** The current stage's count in its own unit: "3 / 12 jobs found". */
function unitCount(r: IntakeRun): string | undefined {
  const unit = r.channel === "read_previews" && r.phase === "harvesting" ? "previews" : PHASE_UNITS[r.phase];
  return r.total && unit ? `${r.done} / ${r.total} ${unit}` : undefined;
}

/** How far through the current stage: its percentage, and its count in its own unit. */
function countFor(r: IntakeRun): string | undefined {
  const count = unitCount(r);
  const stage = stagePercent(r);
  if (stage === undefined) return count;
  return count ? `${stage}% · ${count}` : `${stage}%`;
}

/** UX-01 (17 Nov): the current stage's own percentage, from the run's `stageProgress` or, for a
 *  stage that only counts, its done/total. Undefined when the stage has said neither. */
function stagePercent(r: IntakeRun): number | undefined {
  if (r.stageProgress > 0) return Math.round(r.stageProgress * 100);
  if (r.total > 0) return Math.round((r.done / r.total) * 100);
  return undefined;
}

/** What the run has done, step by step, with what each step found and how long it took. Open
 *  while the run works, folded once it has finished — still there to read back. */
function RunLog({ run }: { run: IntakeRun }) {
  if (!run.log.length) return null;
  const steps = [...run.log].reverse();
  const list = (
    <ol className="mt-2 flex flex-col gap-1 border-l-2 border-line pl-3 text-small">
      {steps.map((step, i) => (
        <li key={`${step.at}-${i}`} className="text-ink-2">
          <span className="text-ink">{step.message}</span>
          <span className="whitespace-nowrap">
            {" "}
            · {formatTime(step.at)}
            {step.ms != null ? ` · ${seconds(step.ms)}` : ""}
          </span>
        </li>
      ))}
    </ol>
  );
  if (run.status === "running" || run.status === "queued") return list;
  return (
    <details className="mt-2">
      <summary className="cursor-pointer text-small font-semibold text-forest-700">
        What this run did ({run.log.length} {run.log.length === 1 ? "step" : "steps"})
      </summary>
      {list}
    </details>
  );
}

function seconds(ms: number): string {
  if (ms < 1000) return "under a second";
  const s = Math.round(ms / 1000);
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`;
}

export function runStatus(r: IntakeRun): string {
  if (r.status === "cancelled") return "Cancelled";
  if (r.status === "failed") return r.errors[0]?.message ?? "Failed";
  if (r.status === "running") {
    // The stage name and its count, from the same two tables the checklist uses — so the line
    // above the bar and the active step below it can never disagree. The counts come from the
    // run rather than a constant: `queries` used to be a hardcoded 20, which was both frozen at
    // "0 / 20" for the whole search and wrong as soon as the query grid changed shape.
    // The whole run here, and the step's own percentage on the step below, so the two numbers
    // never sit side by side with nothing to tell them apart.
    const count = unitCount(r);
    const whole = `${Math.round(r.progress * 100)}% overall`;
    return count ? `${whole} · ${PHASE_LABELS[r.phase]} · ${count}` : `${whole} · ${PHASE_LABELS[r.phase]}…`;
  }
  // Neither of these *finds* anything, by design: they judge jobs WERA already has. "nothing
  // new" — true of every one of them ever — would read as a run that failed.
  if (r.channel === "rescore") return r.total ? `Done · ${r.total} re-scored` : "Done";
  // 23 Nov: what reading the previews came to, as its toast says it.
  if (r.channel === "read_previews") return r.previews ? `Done · ${previewReadMessage(r.previews)}` : "Done";
  // 22 Nov: "Find more" says what it added to the list — the jobs the list now shows, previews it
  // read among them — and only otherwise what it scored that was already waiting there.
  if (r.channel === "score_more") {
    const added = r.newJobs ? ` · ${r.newJobs} added to your list` : r.total ? ` · ${r.total} scored` : "";
    return `Done${added}${queuedText(r)}`;
  }
  const found = r.newJobs ? `${r.newJobs} new ${r.newJobs === 1 ? "job" : "jobs"}` : "nothing new";
  if (r.channel === "board_search") {
    // SRCH-10: what the crawl cache answered for free. Shown rather than netted off, because
    // "0 credits" on its own reads as a run that never happened — the "saved" clause is what
    // says the searches were answered, just not paid for again.
    const saved = r.creditsSaved ? ` · ${r.creditsSaved} saved` : "";
    // SRCH-05: how the pages were read. "18 pages free" is the number that says the local ladder
    // is working; a rising `fallbackPages` is a board that has changed shape, and seeing it here
    // is cheaper than seeing it on the invoice.
    const pages = pagesRead(r);
    return `Done · ${found}${queuedText(r)} · ${r.creditsUsed} credits${saved}${pages}${refusedText(r)}`;
  }
  return `Done · ${found}${refusedText(r)}`;
}

/** 31 Nov: what the provider guards turned away, so "nothing new" reads as the day's share being used, not as
 *  a search that found nothing. Each reason is a sentence the server wrote, shown after the counts. */
function refusedText(r: IntakeRun): string {
  return r.refusals?.length ? ` · ${r.refusals.join(" · ")}` : "";
}

/** SRCH-26: what the search found and left for "Find more" — none of it paid for yet. Links still
 *  to read, not jobs (22 Nov): "35 more queued" was read as 35 jobs. */
function queuedText(r: IntakeRun): string {
  return r.queued ? ` · ${r.queued} more links to read` : "";
}

function pagesRead(r: IntakeRun): string {
  if (!r.localPages && !r.fallbackPages) return "";
  if (!r.fallbackPages) return ` · ${r.localPages} ${r.localPages === 1 ? "page" : "pages"} read free`;
  return ` · ${r.localPages} free, ${r.fallbackPages} paid`;
}

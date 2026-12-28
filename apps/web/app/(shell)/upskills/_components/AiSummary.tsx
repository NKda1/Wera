"use client";

import { Check, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { formatAgo } from "@/lib/format";
import type { UpskillsAiSummary, UpskillsWin } from "@/lib/types";
import { Button, Spinner } from "@/lib/ui/Button";
import { Card } from "@/lib/ui/Card";
import { Dialog } from "@/lib/ui/Dialog";
import { HaveSkillDialog } from "@/lib/ui/HaveSkillDialog";
import { Pill } from "@/lib/ui/Pill";
import { Skeleton } from "@/lib/ui/Skeleton";
// The CV editor's own bullet id, so a saved line looks like one typed there. This panel is loaded
// lazily, so the editor's module comes with it, never with the page.
import { nextBulletId } from "../../cv/_components/RolesSection";
import {
  loadSummary,
  pts,
  quickWinsToAdd,
  rewriteSummary,
  suggestLine,
  winBadge,
  type HaveView,
  type LineDeps,
  type SummaryDeps,
  type SummaryView,
} from "./summaryState";
import { busyKey, useAddSkill } from "./useAddSkill";

const live: SummaryDeps = { get: api.upskillsSummary, post: api.writeUpskillsSummary };
const liveLine: LineDeps = { line: (term) => api.upskillsLine(term), getCv: api.getCv };

/** What the panel's buttons do (4 Dec, M7). Optional on the card, so it renders in tests alone. */
export type WinActions = {
  added: Set<string>;
  busy?: string;
  onAdd: (terms: string[]) => void;
  onHave: (term: string) => void;
};
const noActions: WinActions = { added: new Set(), onAdd: () => {}, onHave: () => {} };

/** 3 Dec: the AI summary panel, shown while the "AI summary" switch is on. Loaded with
 *  `next/dynamic`, so a page with the switch off never downloads it. It reads the kept summary
 *  first (free) and writes one only when there is none or the report has moved — once per version
 *  in a page session; Refresh is the person asking for another.
 *
 *  4 Dec (M7): Luna recommends, and adds on request. A quick win has "Add to skills" (the same add
 *  as the "Where to start" chips, `useAddSkill`); a new skill has "I have this", which asks first,
 *  then shows Luna's suggested CV line to edit and a role to put it under — Save adds the skill and
 *  the line in one CV save, "Add skill only" just the skill, Cancel nothing. "Add all quick wins"
 *  adds every one not added yet, in one save. The first add on the page says what a save sets off
 *  (a re-score), from `rescoreJobs` and `allowance` when the board passes them. */
export function AiSummary({
  version,
  deps = live,
  lineDeps = liveLine,
  rescoreJobs = 0,
  allowance,
}: {
  version: string;
  deps?: SummaryDeps;
  lineDeps?: LineDeps;
  rescoreJobs?: number;
  allowance?: number | null;
}) {
  const [view, setView] = useState<SummaryView>({ kind: "loading" });
  const adds = useAddSkill({ rescoreJobs, allowance });
  const [have, setHave] = useState<HaveView>();

  useEffect(() => {
    let stopped = false;
    void loadSummary(version, deps, (v) => {
      if (!stopped) setView(v);
    });
    return () => {
      stopped = true;
    };
  }, [version, deps]);

  const shown = view.kind === "ready" ? view.summary : view.kind === "loading" ? undefined : view.previous;
  const rewrite = () => void rewriteSummary(version, deps, setView, shown);
  const actions: WinActions = { added: adds.added, busy: adds.busy, onAdd: adds.request, onHave: (term) => setHave({ step: "ask", term }) };
  // A step lands only while the dialog is still open on the same term: a Cancel during "writing" stays cancelled.
  const show = (v: HaveView) => setHave((cur) => (cur && cur.term === v.term ? v : cur));
  const save = async (lineToo: boolean) => {
    if (!have) return;
    const line = lineToo && have.step === "edit" ? { roleId: have.roleId, text: have.line, nextId: nextBulletId } : undefined;
    if (await adds.save([have.term], line)) setHave(undefined);
  };
  return (
    <>
      <AiSummaryCard view={view} onRefresh={rewrite} actions={actions} />
      <Dialog
        open={!!adds.asking}
        onClose={adds.cancel}
        size="sm"
        title={adds.asking?.length === 1 ? `Add ${adds.asking[0]} to your skills?` : `Add ${adds.asking?.length ?? 0} quick wins to your skills?`}
        description={adds.note}
        footer={
          <>
            <Button variant="secondary" onClick={adds.cancel}>
              Cancel
            </Button>
            <Button onClick={adds.confirm}>Add {adds.asking?.length === 1 ? "it" : "them"}</Button>
          </>
        }
      >
        <p className="text-[15px]">
          {adds.asking && adds.asking.length > 1 ? `${adds.asking.join(", ")} go on the end of your skills list.` : "It goes on the end of your skills list."} Nothing else on your
          CV changes, and you can remove {adds.asking && adds.asking.length > 1 ? "them" : "it"} on the CV screen.
        </p>
      </Dialog>
      <HaveDialog
        view={have}
        note={adds.agreed ? undefined : adds.note}
        busy={!!have && adds.busy === busyKey([have.term])}
        onChange={setHave}
        onYes={(term) => void suggestLine(term, lineDeps, show)}
        onSave={(lineToo) => void save(lineToo)}
        onClose={() => setHave(undefined)}
      />
    </>
  );
}

/** "I have this" for a new skill (4 Dec, M7), one step at a time (`HaveView`). 4 Dec (M11): the
 *  dialog itself is `lib/ui/HaveSkillDialog`, shared with the master CV's strength card; this keeps
 *  the panel's props — `onSave(true)` saves the line too, `onSave(false)` the skill only. Exported so
 *  each step renders in tests. `note` is the re-score note, shown before the page's first save. */
export function HaveDialog({
  view,
  note,
  busy,
  onChange,
  onYes,
  onSave,
  onClose,
}: {
  view?: HaveView;
  note?: string;
  busy: boolean;
  onChange: (v: HaveView) => void;
  onYes: (term: string) => void;
  onSave: (lineToo: boolean) => void;
  onClose: () => void;
}) {
  return (
    <HaveSkillDialog
      view={view}
      note={note}
      busy={busy}
      onChange={onChange}
      onYes={onYes}
      onSave={() => onSave(true)}
      onSkillOnly={() => onSave(false)}
      onCancel={onClose}
    />
  );
}

/** The panel as it draws, from a view — split out so it renders in tests without effects. */
export function AiSummaryCard({ view, onRefresh, now, actions = noActions }: { view: SummaryView; onRefresh: () => void; now?: Date; actions?: WinActions }) {
  const busy = view.kind === "loading" || view.kind === "writing";
  const summary = view.kind === "ready" ? view.summary : view.kind === "loading" ? undefined : view.previous;
  return (
    <Card className="p-5 sm:p-6" aria-labelledby="ai-summary-title" aria-busy={busy || undefined}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <h2 id="ai-summary-title" className="flex items-center gap-2 text-[18px] font-bold tracking-[-0.01em]">
          <Sparkles className="size-4 text-forest-700" aria-hidden="true" />
          Your easiest wins
        </h2>
        {view.kind === "ready" ? (
          <button type="button" onClick={onRefresh} className="text-small font-semibold text-forest-700 underline-offset-2 hover:underline pointer-coarse:min-h-10">
            Refresh
          </button>
        ) : null}
      </div>

      {view.kind === "error" ? (
        <div role="alert" className="mt-3 border-2 border-edge bg-mint-50 px-4 py-3 text-small text-ink-2">
          <p>
            The summary didn&apos;t come through this time. {view.message}
          </p>
          <button type="button" onClick={onRefresh} className="mt-1.5 font-semibold text-forest-700 underline-offset-2 hover:underline pointer-coarse:min-h-10">
            Try again
          </button>
        </div>
      ) : null}

      {busy && !summary ? <SummarySkeleton writing={view.kind === "writing"} /> : null}
      {view.kind === "writing" && summary ? (
        <p className="mt-2 text-small text-ink-2" aria-live="polite">
          Writing your summary…
        </p>
      ) : null}
      {summary ? <SummaryBody summary={summary} now={now} dim={busy} actions={actions} /> : null}
    </Card>
  );
}

function SummarySkeleton({ writing }: { writing: boolean }) {
  return (
    <div className="mt-3" role="status">
      <p className="text-small text-ink-2">{writing ? "Writing your summary…" : "Loading your summary…"}</p>
      <Skeleton className="mt-3 h-4 w-full" />
      <Skeleton className="mt-2 h-4 w-4/5" />
      <Skeleton className="mt-5 h-12 w-full" />
      <Skeleton className="mt-2 h-12 w-full" />
    </div>
  );
}

function SummaryBody({ summary, now, dim, actions }: { summary: UpskillsAiSummary; now?: Date; dim: boolean; actions: WinActions }) {
  const n = summary.wins.length;
  const toAdd = quickWinsToAdd(summary, actions.added);
  return (
    <div className={dim ? "opacity-60" : undefined}>
      <p className="mt-2 max-w-3xl text-ink">{summary.overview}</p>
      <p className="mt-2 text-small text-ink-2">
        Your skills list covers about <span className="font-semibold text-ink">{Math.round(summary.baselinePct)}%</span> of what these jobs ask for today.
      </p>

      {n ? (
        <ul className="mt-4 flex flex-col divide-y divide-line border-y border-line">
          {summary.wins.map((w) => (
            <li key={w.term} className="flex items-start justify-between gap-3 py-3">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
                  <span className="font-bold text-ink [overflow-wrap:anywhere]">{w.term}</span>
                  <Pill tone="green" dot={false}>
                    {pts(w.upliftPts)} pts ATS
                  </Pill>
                  <Pill tone={w.status === "quick_win" ? "neutral" : "amber"} dot={false}>
                    {winBadge(w.status)}
                  </Pill>
                </div>
                <p className="mt-1.5 text-ink">{w.action}</p>
                <p className="mt-1 flex flex-wrap gap-x-3 text-small text-ink-2">
                  <span>Where: {w.whereOnCv}</span>
                  <span>
                    {w.jobs} job{w.jobs === 1 ? "" : "s"} ask{w.jobs === 1 ? "s" : ""} for it
                  </span>
                </p>
              </div>
              <WinButton win={w} actions={actions} />
            </li>
          ))}
        </ul>
      ) : null}

      <div className="mt-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
        {n ? (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            <p className="font-semibold text-forest-900">
              Add all {n} → about {pts(summary.combinedUpliftPts)} pts
            </p>
            {toAdd.length ? (
              <button
                type="button"
                onClick={() => actions.onAdd(toAdd)}
                disabled={!!actions.busy}
                aria-busy={actions.busy === busyKey(toAdd) || undefined}
                className={SMALL_BUTTON}
              >
                {actions.busy === busyKey(toAdd) ? <Spinner /> : null}
                Add all quick wins{toAdd.length > 1 ? ` (${toAdd.length})` : ""}
              </button>
            ) : null}
          </div>
        ) : (
          <span />
        )}
        <p className="text-[12px] text-ink-2">
          Written {formatAgo(summary.createdAt, now)}
        </p>
      </div>
    </div>
  );
}

const SMALL_BUTTON =
  "inline-flex min-h-9 shrink-0 items-center gap-1.5 border-2 border-edge bg-surface px-3 text-small font-semibold text-forest-700 transition-colors duration-150 hover:bg-mint-100 disabled:cursor-not-allowed disabled:border-ink-2 disabled:bg-line disabled:text-ink-2 pointer-coarse:min-h-11";

/** A win's one action: "Add to skills" for a quick win (the CV backs it already), "I have this"
 *  for a new skill (asks first), or "Added" once it is on this page's CV. */
function WinButton({ win, actions }: { win: UpskillsWin; actions: WinActions }) {
  if (actions.added.has(win.term)) {
    return (
      <span className="inline-flex min-h-9 shrink-0 items-center gap-1 text-small font-semibold text-forest-700">
        <Check className="size-4" aria-hidden="true" />
        Added
      </span>
    );
  }
  const working = actions.busy === busyKey([win.term]);
  return win.status === "quick_win" ? (
    <button
      type="button"
      onClick={() => actions.onAdd([win.term])}
      disabled={!!actions.busy}
      aria-busy={working || undefined}
      aria-label={`Add ${win.term} to my skills`}
      className={SMALL_BUTTON}
    >
      {working ? <Spinner /> : null}
      Add to skills
    </button>
  ) : (
    <button type="button" onClick={() => actions.onHave(win.term)} disabled={!!actions.busy} aria-busy={working || undefined} className={SMALL_BUTTON}>
      {working ? <Spinner /> : null}I have this<span className="sr-only">: {win.term}</span>
    </button>
  );
}

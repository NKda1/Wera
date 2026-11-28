"use client";

import { Check, ChevronDown, Plus } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useId, useState } from "react";
import { api } from "@/lib/api";
import type { NextMove, QuickWin } from "@/lib/types";
import { Button, Spinner } from "@/lib/ui/Button";
import { Card } from "@/lib/ui/Card";
import { Chip } from "@/lib/ui/Chip";
import { cn } from "@/lib/ui/cn";
import { Dialog } from "@/lib/ui/Dialog";
import { useToast } from "@/lib/ui/Toast";
import { MOVE_KINDS, MOVES_SHOWN, moveDetails, moveLine, movesInView, rescoreNote, withSkill } from "@/lib/upskills";

// Two text sizes on this card, no more: 15px for what you read, `text-small` for what supports it.
const LABEL = "text-small font-semibold uppercase tracking-[0.04em] text-ink-2";

/** UPSK-08 (23 Nov): the front of the page, above the charts — where to start. Redesigned the
 *  same day for calm (the user: "very cluttered and hard to use"):
 *
 *  * one plain summary — the analyst's two or three sentences, held to the report's terms in the
 *    agent, or one line saying when it will come;
 *  * "Your next moves": the heaviest three, "Show all (n)" for the rest. Each is one line — the
 *    term, its kind as a badge, and what would close it in muted text. Who asks and the analyst's
 *    word on which roles sit behind a "More" disclosure, never a tooltip. A click on the term
 *    opens its row in the table below;
 *  * "Quick wins" as compact chips, each with a "+" ("Add X to my skills"): the ordinary CV save,
 *    adding to the skills list only, never deleting (CV-08). The first add asks first, because a
 *    CV change re-scores the shortlist. The CV lines behind them are one disclosure away.
 *
 *  This replaces the old "Already on your CV — say so" card; the chart's quick-win clicks land
 *  here (`winAnchor`). */
export function StartCard({
  summary,
  moves,
  wins,
  jobs,
  rescoreJobs,
  allowance,
  win,
  winAnchor,
  onMove,
}: {
  summary?: string | null;
  moves: NextMove[];
  wins: QuickWin[];
  jobs: number;
  rescoreJobs: number;
  allowance?: number | null;
  win: string | null;
  winAnchor: (term: string) => string;
  onMove: (term: string) => void;
}) {
  const toast = useToast();
  const router = useRouter();
  const id = useId();
  const [added, setAdded] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState<string>();
  const [asking, setAsking] = useState<QuickWin>();
  const [agreed, setAgreed] = useState(false);
  const [all, setAll] = useState(false);
  const [lines, setLines] = useState(false);
  const { shown, total } = movesInView(moves, all);

  // A quick win's bar in the charts lands on its chip; its CV line comes into view with it.
  useEffect(() => {
    if (win) setLines(true);
  }, [win]);

  const add = async (w: QuickWin) => {
    setAsking(undefined);
    setAgreed(true);
    setBusy(w.term);
    try {
      const cv = await api.getCv();
      const next = withSkill(cv, w.term);
      if (next !== cv) await api.putCv(next);
      setAdded((s) => new Set(s).add(w.term));
      toast({
        tone: "ok",
        message: next === cv ? `${w.term} is in your skills already.` : `Added ${w.term} to your skills. Re-scoring your shortlist…`,
        action: { label: "Open CV", onClick: () => router.push("/cv") },
      });
    } catch (err) {
      toast({ tone: "error", message: err instanceof Error ? err.message : `Couldn't add ${w.term}.` });
    } finally {
      setBusy(undefined);
    }
  };

  return (
    <Card className="p-5 sm:p-7" aria-labelledby="start-title">
      <h2 id="start-title" className="text-[15px] font-bold text-forest-900">
        Where to start
      </h2>
      {summary ? (
        <p className="mt-2 max-w-[68ch] text-[15px] leading-relaxed text-ink">{summary}</p>
      ) : (
        <p className="mt-2 text-[15px] text-ink-2">A short summary of what these jobs ask of your CV comes after your next search.</p>
      )}

      <div className="mt-7 grid gap-x-10 gap-y-8 md:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <section aria-labelledby="moves-title">
          <h3 id="moves-title" className={LABEL}>
            Your next moves
          </h3>
          {total ? (
            <>
              <ol className="mt-3 divide-y divide-line border-y border-line">
                {shown.map((m, i) => (
                  <Move key={m.term} move={m} jobs={jobs} detailsId={`${id}-move-${i}`} onMove={onMove} />
                ))}
              </ol>
              {total > MOVES_SHOWN ? (
                <button
                  type="button"
                  onClick={() => setAll((a) => !a)}
                  aria-expanded={all}
                  className="mt-2 inline-flex min-h-9 items-center text-small font-semibold text-forest-700 underline-offset-2 hover:underline pointer-coarse:min-h-11"
                >
                  {all ? "Show fewer" : `Show all (${total})`}
                </button>
              ) : null}
            </>
          ) : (
            <p className="mt-3 text-small text-ink-2">Nothing missing in this view: your CV shows what these posts ask for.</p>
          )}
        </section>

        <section aria-labelledby="wins-title">
          <h3 id="wins-title" className={LABEL}>
            Quick wins
          </h3>
          <p className="mt-3 text-small text-ink-2">Your CV shows these in a line, but your skills list doesn&apos;t name them. Add the ones you&apos;d claim.</p>
          {wins.length ? (
            <>
              <ul className="mt-3 flex flex-wrap gap-2">
                {wins.map((w) => {
                  const done = added.has(w.term) || w.inSkills;
                  return (
                    <li
                      key={w.term}
                      id={winAnchor(w.term)}
                      tabIndex={-1}
                      className={cn(
                        "inline-flex max-w-full scroll-mt-24 items-center border bg-surface text-small font-semibold text-ink outline-none focus-visible:ring-2 focus-visible:ring-forest-700",
                        win === w.term ? "border-forest-700 bg-mint-100" : "border-line",
                      )}
                    >
                      <span className="py-1.5 pr-1 pl-3 [overflow-wrap:anywhere]">{w.term}</span>
                      {done ? (
                        <span className="inline-flex size-9 shrink-0 items-center justify-center text-forest-700 pointer-coarse:size-11">
                          <Check className="size-4" aria-hidden="true" />
                          <span className="sr-only">Added</span>
                        </span>
                      ) : (
                        <button
                          type="button"
                          aria-label={`Add ${w.term} to my skills`}
                          aria-busy={busy === w.term || undefined}
                          disabled={!!busy}
                          onClick={() => (agreed ? void add(w) : setAsking(w))}
                          className="inline-flex size-9 shrink-0 items-center justify-center border-l border-line text-forest-700 transition-colors duration-150 hover:bg-mint-100 disabled:opacity-50 pointer-coarse:size-11"
                        >
                          {busy === w.term ? <Spinner /> : <Plus className="size-4" aria-hidden="true" />}
                        </button>
                      )}
                    </li>
                  );
                })}
              </ul>
              <button
                type="button"
                onClick={() => setLines((o) => !o)}
                aria-expanded={lines}
                aria-controls={`${id}-lines`}
                className="mt-3 inline-flex min-h-9 items-center gap-1 text-small font-semibold text-forest-700 underline-offset-2 hover:underline pointer-coarse:min-h-11"
              >
                Where your CV shows them
                <ChevronDown className={cn("size-4 transition-transform duration-150", lines && "rotate-180")} aria-hidden="true" />
              </button>
              <ul id={`${id}-lines`} hidden={!lines} className="mt-2 space-y-3">
                {wins.map((w) => (
                  <li key={w.term} className={cn("text-small", win === w.term && "bg-mint-100")}>
                    <span className="font-semibold text-ink">{w.term}</span>
                    {w.line ? <span className="text-ink-2"> · “{w.line}”</span> : null}
                    {/* UPSK-08: the analyst's line on how to show it, once it has labelled the term. */}
                    {w.evidence ? <span className="block text-ink-2">{w.evidence}</span> : null}
                  </li>
                ))}
              </ul>
            </>
          ) : (
            <p className="mt-3 text-small text-ink-2">
              None in this view. Skills you add on{" "}
              <Link href="/cv" className="underline hover:text-forest-700">
                your CV
              </Link>{" "}
              stop being quick wins.
            </p>
          )}
        </section>
      </div>

      <Dialog
        open={!!asking}
        onClose={() => setAsking(undefined)}
        size="sm"
        title={asking ? `Add ${asking.term} to your skills?` : "Add to your skills?"}
        description={rescoreNote(rescoreJobs, allowance)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setAsking(undefined)}>
              Cancel
            </Button>
            <Button onClick={() => asking && void add(asking)}>Add it</Button>
          </>
        }
      >
        <p className="text-[15px]">It goes on the end of your skills list. Nothing else on your CV changes, and you can remove it on the CV screen.</p>
      </Dialog>
    </Card>
  );
}

/** One next move: term, kind and what would close it on one line; who asks behind "More". */
function Move({ move, jobs, detailsId, onMove }: { move: NextMove; jobs: number; detailsId: string; onMove: (term: string) => void }) {
  const [open, setOpen] = useState(false);
  const details = moveDetails(move, jobs);
  return (
    <li className="py-3.5">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
            <button
              type="button"
              onClick={() => onMove(move.term)}
              className="text-left text-[15px] font-semibold text-forest-900 underline-offset-2 [overflow-wrap:anywhere] hover:text-forest-700 hover:underline"
            >
              {move.term}
            </button>
            <Chip variant="outline">{MOVE_KINDS[move.kind]}</Chip>
          </div>
          <p className="mt-1 text-small text-ink-2">{moveLine(move, jobs)}</p>
          {details.length ? (
            <p id={detailsId} hidden={!open} className="mt-1.5 text-small text-ink-2">
              {details.join(" · ")}
            </p>
          ) : null}
        </div>
        {details.length ? (
          <button
            type="button"
            onClick={() => setOpen((o) => !o)}
            aria-expanded={open}
            aria-controls={detailsId}
            aria-label={`More about ${move.term}`}
            className="-mr-1.5 inline-flex size-9 shrink-0 items-center justify-center text-ink-2 transition-colors duration-150 hover:bg-mint-100 hover:text-ink pointer-coarse:size-11"
          >
            <ChevronDown className={cn("size-4 transition-transform duration-150", open && "rotate-180")} aria-hidden="true" />
          </button>
        ) : null}
      </div>
    </li>
  );
}

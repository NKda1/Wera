"use client";

import { Check, Sparkles } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { formatAgo } from "@/lib/format";
import type { CvReview, CvStrength, MasterCV, StrengthGap, StrengthReason } from "@/lib/types";
import { Button } from "@/lib/ui/Button";
import { Card } from "@/lib/ui/Card";
import { HaveSkillDialog } from "@/lib/ui/HaveSkillDialog";
import { Pill } from "@/lib/ui/Pill";
import { Skeleton } from "@/lib/ui/Skeleton";
import { useToast } from "@/lib/ui/Toast";
import { cn } from "@/lib/ui/cn";
import { suggestLine, withLine, withSkill, type HaveView, type LineDeps } from "@/lib/upskills";
import { pct } from "../_lib/editor";
import { nextBulletId } from "./RolesSection";
import { DotShadow } from "@/lib/ui/DotShadow";

// ---- the arithmetic, kept pure so it is tested on its own ----

/** The skills editor's add (`SkillsEditor`'s `add`): the skill on the end of the list, marked
 *  proficient when new, and the same CV back when the list already names it. */
export function draftWithSkill(cv: MasterCV, term: string): MasterCV {
  const name = term.trim();
  const next = withSkill(cv, name);
  if (next === cv) return cv;
  return { ...next, skills: next.skills.map((s) => (s.name === name && !s.level ? { ...s, level: "proficient" as const } : s)) };
}

/** "I have this", saved into the draft: the skill, and Luna's line as edited under the chosen role. */
export function draftWithLine(cv: MasterCV, term: string, line: string, roleId: string): MasterCV {
  return withLine(draftWithSkill(cv, term), roleId, line, nextBulletId);
}

/** Whether the draft's skills list already names `term` (under its name or an alias). */
export const inDraft = (cv: MasterCV, term: string) => withSkill(cv, term) === cv;

/** The trend against the jobs still scored for the previous CV version, when the agent has one. */
export function trendOf(s: Pick<CvStrength, "score" | "previousScore" | "previousCvVersion">): { dir: "up" | "down" | "level"; delta: number; version: number } | null {
  if (s.score == null || s.previousScore == null || s.previousCvVersion == null) return null;
  const delta = Math.round((s.score - s.previousScore) * 10) / 10;
  return { dir: delta > 0 ? "up" : delta < 0 ? "down" : "level", delta: Math.abs(delta), version: s.previousCvVersion };
}

export function trendText(t: NonNullable<ReturnType<typeof trendOf>>): string {
  if (t.dir === "level") return `Level with version ${t.version}`;
  return `${t.dir === "up" ? "▲" : "▼"} ${t.delta.toFixed(1)} since version ${t.version}`;
}

/** The review's button: "Write the review" with none yet, "Rewrite" when the kept one was written
 *  for older numbers, none when it is current. */
export const reviewAction = (s: Pick<CvStrength, "review" | "reviewStale">): "write" | "rewrite" | null =>
  !s.review ? "write" : s.reviewStale ? "rewrite" : null;

export const weakestOf = (s: Pick<CvStrength, "parts">) => s.parts.find((p) => p.weakest);

/** 6 Dec (M24): when the review was written — never by which model (that stays in telemetry). */
export function reviewWritten(s: Pick<CvStrength, "review" | "reviewStale">, now?: Date): string {
  if (!s.review) return "";
  return `${s.reviewStale ? "Written for older numbers · " : "Written "}${formatAgo(s.review.createdAt, now)}`;
}

/** 6 Dec (M25): a reason WERA counted, as the card lists it: "3+ years of experience: 41 of 179 jobs". */
export const reasonText = (r: StrengthReason, jobs: number) => `${r.label}: ${r.jobs} of ${jobs} job${jobs === 1 ? "" : "s"}`;

/** 6 Dec (M25): the gap a review fix names, so the fix offers the gap's own Add or "I have this". */
export const gapOf = (s: Pick<CvStrength, "gaps">, term: string | null | undefined): StrengthGap | undefined =>
  term ? s.gaps.find((g) => g.term.toLowerCase() === term.toLowerCase()) : undefined;

const jobs = (n: number) => `${n} job${n === 1 ? "" : "s"}`;

// ---- re-scoring after a save (6 Dec, M22) ----

/** How often the card asks again while a save's re-score runs, and for how long at most. */
export const POLL_MS = 5_000;
export const POLL_CAP_MS = 10 * 60_000;

/** Whether to ask again: a re-score is going and the card hasn't been asking for ten minutes. */
export const shouldPoll = (s: Pick<CvStrength, "rescoring">, startedAt: number, now: number) => s.rescoring && now - startedAt < POLL_CAP_MS;

/** The line beside the score while it isn't all this CV's yet: the jobs a save's re-score has left
 *  to do, and whether the numbers are still the previous CV's (`fromPrevious`). None when every
 *  counted job is scored against this CV. Not running with jobs left is the day's limit or the
 *  week's budget, which the Jobs screen explains. */
export function rescoreStatus(s: Pick<CvStrength, "rescoring" | "staleJobs" | "fromPrevious">): string | null {
  const n = s.staleJobs;
  const wait = n === 1 ? "waits" : "wait";
  if (s.fromPrevious) return s.rescoring ? `From your previous CV — re-scoring ${jobs(n)} against your new CV…` : `From your previous CV — ${jobs(n)} ${wait} to be re-scored`;
  if (!n) return null;
  return s.rescoring ? `Re-scoring ${jobs(n)} against your new CV…` : `${jobs(n)} still scored against an older CV ${wait} to be re-scored`;
}

// ---- the card ----

export type StrengthDeps = { get: () => Promise<CvStrength>; review: (force?: boolean) => Promise<CvReview> };
const live: StrengthDeps = { get: api.cvStrength, review: api.writeCvReview };

/**
 * CV strength (4 Dec, M9): the master CV reviewed against every job WERA's searches scored — "so at
 * a glance one knows what's wrong with their CV" (the user). The mean fit with its share of strong
 * matches and the trend, the weakest of the four fit parts, each search title's jobs with its best
 * match, the top gaps, and Luna's review on demand (one paid call per version) — since 6 Dec (M25) a
 * one-sentence diagnosis and up to three numbered fixes, each tied to a reason counted in code and
 * listed under the parts; a fix that names a gap carries the gap's own Add or "I have this".
 *
 * Loaded after the page, like the insights, and again whenever a save makes a new version. 4 Dec
 * (M11): a quick win's **Add** and a gap's **I have this** (the Upskills dialog, `HaveSkillDialog`)
 * write into the editor's draft through `onDraft`, the skills editor's rule, so unsaved edits are
 * kept; the editor's Save saves them with everything else.
 */
export function StrengthCard({
  version,
  draft,
  onDraft,
  deps = live,
  lineDeps,
}: {
  version: number;
  draft: MasterCV;
  onDraft: (fn: (cv: MasterCV) => MasterCV) => void;
  deps?: StrengthDeps;
  lineDeps?: LineDeps;
}) {
  const toast = useToast();
  const [strength, setStrength] = useState<CvStrength | null>(null);
  const [failed, setFailed] = useState<string>();
  const [writing, setWriting] = useState(false);
  const [reviewError, setReviewError] = useState<string>();
  const [have, setHave] = useState<HaveView>();

  // 6 Dec (M22): asked again every `POLL_MS` while a save's re-score runs (`rescoring`), so the new
  // numbers arrive as the scores land rather than on the next visit; never past `POLL_CAP_MS`, and
  // stopped when the card goes. A failed ask while polling keeps the numbers shown and tries again.
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const started = Date.now();
    let loaded = false;
    const load = () =>
      deps.get().then(
        (s) => {
          if (stopped) return;
          loaded = true;
          setStrength(s);
          setFailed(undefined);
          if (shouldPoll(s, started, Date.now())) timer = setTimeout(load, POLL_MS);
        },
        (e: unknown) => {
          if (stopped) return;
          if (!loaded) return setFailed(e instanceof Error ? e.message : "Couldn't load it.");
          if (Date.now() - started < POLL_CAP_MS) timer = setTimeout(load, POLL_MS);
        },
      );
    load();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [version, deps]);

  const writeReview = async (force: boolean) => {
    setWriting(true);
    setReviewError(undefined);
    try {
      const review = await deps.review(force);
      setStrength((s) => (s ? { ...s, review, reviewStale: false } : s));
    } catch (e) {
      setReviewError(e instanceof Error ? e.message : "Couldn't write the review.");
    } finally {
      setWriting(false);
    }
  };

  const added = (what: string) => toast({ tone: "ok", message: `${what} Save your CV to keep it.` });
  const addSkill = (term: string) => {
    onDraft((d) => draftWithSkill(d, term));
    added(`Added ${term} to your skills.`);
  };
  // Luna writes for the saved CV's roles; the dialog offers the draft's, so a role added but not
  // saved yet can be picked too.
  const lines: LineDeps = lineDeps ?? { line: (term) => api.upskillsLine(term), getCv: async () => draft };
  const show = (v: HaveView) => setHave((cur) => (cur && cur.term === v.term ? v : cur));

  return (
    <>
      <StrengthBody
        strength={strength}
        failed={failed}
        draft={draft}
        writing={writing}
        reviewError={reviewError}
        onReview={(force) => void writeReview(force)}
        onAdd={addSkill}
        onHave={(term) => setHave({ step: "ask", term })}
      />
      <HaveSkillDialog
        view={have}
        busy={false}
        saveHelp={(term) => `Save puts ${term} in your skills and this line under the role below, in your draft; save your CV to keep them.`}
        onChange={setHave}
        onYes={(term) => void suggestLine(term, lines, show)}
        onSave={(line, roleId) => {
          if (!have) return;
          const role = draft.experience.find((r) => r.id === roleId)?.title ?? "that role";
          onDraft((d) => draftWithLine(d, have.term, line, roleId));
          added(`Added ${have.term} to your skills and a line under ${role}.`);
          setHave(undefined);
        }}
        onSkillOnly={() => {
          if (have) addSkill(have.term);
          setHave(undefined);
        }}
        onCancel={() => setHave(undefined)}
      />
    </>
  );
}

const SMALL_BUTTON =
  "inline-flex min-h-9 shrink-0 items-center gap-1.5 border-2 border-edge bg-surface px-3 text-small font-semibold text-forest-700 transition-colors duration-150 hover:bg-mint-100 disabled:cursor-not-allowed disabled:border-ink-2 disabled:bg-line disabled:text-ink-2 pointer-coarse:min-h-11";

/** A gap's action — Added when the draft lists it, Add for a quick win, else "I have this" — shared by
 *  the gaps list and a review fix that names the gap (6 Dec, M25). */
function GapAction({ gap, draft, onAdd, onHave }: { gap: StrengthGap; draft: MasterCV; onAdd: (term: string) => void; onHave: (term: string) => void }) {
  if (inDraft(draft, gap.term))
    return (
      <span className="inline-flex min-h-9 items-center gap-1 text-small font-semibold text-forest-700">
        <Check className="size-4" aria-hidden="true" />
        Added
      </span>
    );
  if (gap.status === "quick_win")
    return (
      <button type="button" onClick={() => onAdd(gap.term)} aria-label={`Add ${gap.term} to my skills`} className={SMALL_BUTTON}>
        Add
      </button>
    );
  return (
    <button type="button" onClick={() => onHave(gap.term)} className={SMALL_BUTTON}>
      I have this<span className="sr-only">: {gap.term}</span>
    </button>
  );
}

/** The card as it draws, from props — split out so it renders in tests without effects. */
export function StrengthBody({
  strength,
  failed,
  draft,
  writing = false,
  reviewError,
  now,
  onReview,
  onAdd,
  onHave,
}: {
  strength: CvStrength | null;
  failed?: string;
  draft: MasterCV;
  writing?: boolean;
  reviewError?: string;
  now?: Date;
  onReview: (force: boolean) => void;
  onAdd: (term: string) => void;
  onHave: (term: string) => void;
}) {
  if (failed) return <p className="mt-5 text-small text-ink-2">Your CV strength isn&apos;t available right now: {failed}</p>;
  if (!strength) return <Skeleton className="mt-5 h-40 w-full" />;
  const s = strength;
  return (
    <Card className="mt-5 p-5 sm:p-6" aria-labelledby="strength-title">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 id="strength-title" className="text-[18px] font-bold tracking-[-0.01em]">
          CV strength
        </h2>
        <p className="text-small text-ink-2">
          Version {s.cvVersion} as saved, against the jobs your searches scored in the last {s.windowDays} days
        </p>
      </div>
      {rescoreStatus(s) ? (
        <p role="status" className={cn("mt-2 text-small font-semibold", s.rescoring ? "text-forest-700" : "text-amber-700")}>
          {rescoreStatus(s)}
        </p>
      ) : null}
      {s.jobs === 0 || s.score == null ? (
        <p className="mt-3 text-[15px] text-ink-2">Run a search and WERA will review your CV against what it finds.</p>
      ) : (
        <Scored s={s} draft={draft} writing={writing} reviewError={reviewError} now={now} onReview={onReview} onAdd={onAdd} onHave={onHave} />
      )}
    </Card>
  );
}

function Scored({
  s,
  draft,
  writing,
  reviewError,
  now,
  onReview,
  onAdd,
  onHave,
}: {
  s: CvStrength;
  draft: MasterCV;
  writing: boolean;
  reviewError?: string;
  now?: Date;
  onReview: (force: boolean) => void;
  onAdd: (term: string) => void;
  onHave: (term: string) => void;
}) {
  const trend = trendOf(s);
  const weakest = weakestOf(s);
  const action = reviewAction(s);
  return (
    <>
      <div className="mt-4 grid gap-x-8 gap-y-5 md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <div>
          <p className="text-ink">
            {/* FinalMasterCV: the score in a box, as the job score boxes. */}
            <span className="inline-flex h-[84px] min-w-[84px] items-center justify-center border-2 border-edge bg-surface px-2 font-mono text-[34px] leading-none text-forest-900 shadow-hard-sm-accent">
              {s.score!.toFixed(1)}
            </span>
            <span className="ml-1 text-[18px] font-semibold text-ink-2">/ 10</span>
            <span className="ml-2 text-[15px] text-ink-2">across {jobs(s.jobs)}</span>
          </p>
          <p className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-small text-ink-2">
            <span>
              <span className="font-semibold text-ink">{pct(s.strongShare ?? 0)}</span> strong matches (fit {s.strongAt} or more)
            </span>
            {trend ? (
              <span className={cn("font-semibold", trend.dir === "up" ? "text-forest-700" : trend.dir === "down" ? "text-amber-700" : "text-ink-2")}>{trendText(trend)}</span>
            ) : null}
          </p>
          {weakest ? (
            <p className="mt-3">
              <Pill tone="amber" dot={false}>
                Weakest: {weakest.label} {weakest.score.toFixed(1)}
              </Pill>
            </p>
          ) : null}
          <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 text-small">
            {s.parts.map((p) => (
              <div key={p.part} className="flex justify-between gap-2 border-b border-line py-1">
                <dt className={cn("text-ink-2", p.weakest && "font-semibold text-amber-700")}>{p.label}</dt>
                <dd className={cn("font-semibold tabular-nums", p.weakest ? "text-amber-700" : "text-ink")}>{p.score.toFixed(1)}</dd>
              </div>
            ))}
          </dl>
          {s.reasons.length ? (
            <div className="mt-3">
              <h3 className="text-[12px] font-semibold text-ink-2">What WERA counted in these jobs</h3>
              <ul className="mt-1 space-y-0.5 text-small text-ink">
                {s.reasons.map((r) => (
                  <li key={r.kind} className="tabular-nums">
                    {reasonText(r, s.jobs)}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>

        <DotShadow tone="soft" offset={12}>
        <section aria-labelledby="review-title" className="border-2 border-edge bg-surface px-4 py-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 id="review-title" className="flex items-center gap-1.5 text-small font-semibold text-forest-900">
              <Sparkles className="size-4" aria-hidden="true" />
              The review
            </h3>
            {action ? (
              <Button variant={action === "write" ? "primary" : "secondary"} className="min-h-9 px-3 text-small" busy={writing} disabled={writing} onClick={() => onReview(action === "rewrite")}>
                {action === "write" ? "Write the review" : "Rewrite"}
              </Button>
            ) : null}
          </div>
          {s.review ? (
            <div className={cn(writing && "opacity-60")}>
              {/* 6 Dec (M25): the diagnosis, then the numbered fixes; a review kept from before has only its text. */}
              {s.review.diagnosis ? (
                <>
                  <p className="mt-2 text-[15px] font-semibold text-ink">{s.review.diagnosis}</p>
                  {s.review.fixes.length ? (
                    <ol className="mt-2.5 space-y-3">
                      {s.review.fixes.map((f, i) => {
                        const gap = gapOf(s, f.term);
                        return (
                          <li key={i} className="flex gap-2.5">
                            <span aria-hidden="true" className="mt-0.5 inline-flex size-5 shrink-0 items-center justify-center rounded-full bg-forest-700 text-[12px] font-bold text-white tabular-nums">
                              {i + 1}
                            </span>
                            <div className="min-w-0 flex-1">
                              <p className="text-[12px] font-semibold tracking-[0.04em] text-forest-700 uppercase [overflow-wrap:anywhere]">{f.area}</p>
                              <p className="text-small text-ink-2">{f.reason}</p>
                              <p className="text-[15px] text-ink">{f.action}</p>
                              {gap ? (
                                <div className="mt-1">
                                  <GapAction gap={gap} draft={draft} onAdd={onAdd} onHave={onHave} />
                                </div>
                              ) : null}
                            </div>
                          </li>
                        );
                      })}
                    </ol>
                  ) : null}
                </>
              ) : (
                <p className="mt-2 text-[15px] text-ink">{s.review.text}</p>
              )}
              <p className="mt-2 text-[12px] text-ink-2">{reviewWritten(s, now)}</p>
            </div>
          ) : (
            <p className="mt-2 text-small text-ink-2">
              {writing ? "Luna is reading the numbers…" : "Luna reads these numbers and names what holds your CV back, with up to three fixes tied to what WERA counted. One small model call."}
            </p>
          )}
          {reviewError ? (
            <p role="alert" className="mt-2 text-small text-amber-700">
              The review didn&apos;t come through this time. {reviewError}
            </p>
          ) : null}
        </section>
        </DotShadow>
      </div>

      {s.searches.length ? (
        <div className="mt-5 overflow-x-auto">
          <table className="w-full min-w-[480px] text-left text-small">
            <caption className="sr-only">How your CV does on each search</caption>
            <thead className="text-ink-2">
              <tr className="border-b border-line">
                <th scope="col" className="py-1.5 pr-3 font-semibold">
                  Search
                </th>
                <th scope="col" className="py-1.5 pr-3 text-right font-semibold">
                  Jobs
                </th>
                <th scope="col" className="py-1.5 pr-3 text-right font-semibold">
                  Average
                </th>
                <th scope="col" className="py-1.5 pr-3 text-right font-semibold">
                  Strong
                </th>
                <th scope="col" className="py-1.5 font-semibold">
                  Best match
                </th>
              </tr>
            </thead>
            <tbody>
              {s.searches.map((x) => (
                <tr key={x.title} className="border-b border-line">
                  <th scope="row" className="py-1.5 pr-3 font-semibold text-ink">
                    {x.title}
                  </th>
                  <td className="py-1.5 pr-3 text-right tabular-nums">{x.jobs}</td>
                  <td className="py-1.5 pr-3 text-right font-semibold tabular-nums">{x.score.toFixed(1)}</td>
                  <td className="py-1.5 pr-3 text-right tabular-nums">{pct(x.strongShare)}</td>
                  <td className="py-1.5">
                    {x.bestJobTitle ? (
                      <Link href="/jobs" className="text-forest-700 underline-offset-2 [overflow-wrap:anywhere] hover:underline">
                        {x.bestJobTitle}
                        {x.bestScore != null ? <span className="text-ink-2"> · {x.bestScore.toFixed(1)}</span> : null}
                      </Link>
                    ) : (
                      "–"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      {s.gaps.length ? (
        <section aria-labelledby="gaps-title" className="mt-5">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 id="gaps-title" className="text-small font-semibold text-ink-2">
              What the jobs ask for that your skills list doesn&apos;t show
            </h3>
            <Link href="/upskills" className="text-small font-semibold text-forest-700 underline-offset-2 hover:underline">
              See all in Upskills
            </Link>
          </div>
          <ul className="mt-2 divide-y divide-line border-y border-line">
            {s.gaps.map((g) => (
              <li key={g.term} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-1.5">
                <span className="min-w-0 flex-1 text-[15px] font-semibold text-ink [overflow-wrap:anywhere]">{g.term}</span>
                <span className="text-small text-ink-2 tabular-nums">{jobs(g.jobs)}</span>
                <Pill tone={g.status === "quick_win" ? "neutral" : "amber"} dot={false}>
                  {g.status === "quick_win" ? "On your CV, not listed" : "Not on your CV"}
                </Pill>
                <GapAction gap={g} draft={draft} onAdd={onAdd} onHave={onHave} />
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </>
  );
}

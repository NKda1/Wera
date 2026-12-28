"use client";

import { acceptAllOf, acceptedCount, type DiffPart, type ImproveView, toggled, wordDiff } from "@/lib/cvImprove";
import { roleLabel } from "@/lib/cvUpgrade";
import type { ImproveProposal, MasterCV } from "@/lib/types";
import { Button, Spinner } from "@/lib/ui/Button";
import { Chip, ChipList } from "@/lib/ui/Chip";
import { Dialog } from "@/lib/ui/Dialog";
import { Checkbox } from "@/lib/ui/Field";
import { cn } from "@/lib/ui/cn";

const TITLE = "Improve with Luna";
const jobs = (n: number) => `${n} job${n === 1 ? "" : "s"}`;

type Review = Extract<ImproveView, { step: "review" }>;

/** One side of a line, its changed words marked: struck through on the before, highlighted on the after. */
function Diffed({ parts, side }: { parts: DiffPart[]; side: "before" | "after" }) {
  return (
    <>
      {parts.map((p, i) => (
        <span key={i}>
          {i ? " " : ""}
          {p.changed ? (
            side === "before" ? (
              <del className="text-ink-2 decoration-red-700/60">{p.text}</del>
            ) : (
              <ins className="bg-mint-100 font-medium text-forest-900 no-underline">{p.text}</ins>
            )
          ) : (
            p.text
          )}
        </span>
      ))}
    </>
  );
}

/** A changed line: what it was and what Luna wrote, labelled, the keywords it gained, and whether to keep it. */
function Change({ label, before, after, keywords, accepted, onAccept }: { label: string; before: string; after: string; keywords: string[]; accepted: boolean; onAccept: (on: boolean) => void }) {
  const diff = wordDiff(before, after);
  return (
    <li className={cn("rounded-control border p-3", accepted ? "border-forest-700 bg-surface" : "border-line bg-mint-50 opacity-80")}>
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
        <h4 className="min-w-0 text-small font-semibold text-ink-2 [overflow-wrap:anywhere]">{label}</h4>
        <Checkbox className="min-h-11 shrink-0 py-0" label={<span className="text-small">Accept</span>} aria-label={`Accept the change to ${label}`} checked={accepted} onChange={(e) => onAccept(e.target.checked)} />
      </div>
      <dl className="mt-1 grid gap-1.5 text-[15px] sm:grid-cols-[4.5rem_minmax(0,1fr)]">
        <dt className="text-small font-semibold text-ink-2">Before</dt>
        <dd className="[overflow-wrap:anywhere]">
          <Diffed parts={diff.before} side="before" />
        </dd>
        <dt className="text-small font-semibold text-forest-900">After</dt>
        <dd className="[overflow-wrap:anywhere]">
          <Diffed parts={diff.after} side="after" />
        </dd>
      </dl>
      {keywords.length ? (
        <ChipList className="mt-2">
          {keywords.map((k) => (
            <Chip key={k} title="A keyword your jobs ask for, now in this line">
              + {k}
            </Chip>
          ))}
        </ChipList>
      ) : null}
    </li>
  );
}

function where(cv: MasterCV, roleId: string): string {
  const role = [...cv.experience, ...cv.projects].find((r) => r.id === roleId);
  return role ? roleLabel(role) : "A line";
}

function ReviewList({ view, cv, onChange }: { view: Review; cv: MasterCV; onChange: (v: ImproveView) => void }) {
  const p: ImproveProposal = view.proposal;
  const { accept } = view;
  const set = (patch: Partial<typeof accept>) => onChange({ ...view, accept: { ...accept, ...patch } });
  const nothing = !p.summary && !p.lines.length && !p.skills;
  if (nothing) {
    return <p className="text-[15px]">Luna found nothing to change: your lines are already short and strong. Nothing has been added to your draft.</p>;
  }
  const counts = new Map<string, number>();
  return (
    <>
      <ul className="space-y-3" aria-label="Luna's changes">
        {p.summary ? (
          <Change label="Summary" before={p.summary.before} after={p.summary.after} keywords={p.summary.keywords} accepted={accept.summary} onAccept={(on) => set({ summary: on })} />
        ) : null}
        {p.lines.map((l) => {
          const n = (counts.get(l.roleId) ?? 0) + 1;
          counts.set(l.roleId, n);
          return (
            <Change
              key={l.id}
              label={`${where(cv, l.roleId)} · line ${n}`}
              before={l.before}
              after={l.after}
              keywords={l.keywords}
              accepted={!!accept.lines[l.id]}
              onAccept={(on) => set({ lines: { ...accept.lines, [l.id]: on } })}
            />
          );
        })}
      </ul>
      {p.skills ? (
        <section className={cn("mt-3 rounded-control border p-3", accept.skills ? "border-forest-700" : "border-line bg-mint-50 opacity-80")} aria-labelledby="improve-skills">
          <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
            <h4 id="improve-skills" className="text-small font-semibold text-ink-2">
              Skills list, tidied
            </h4>
            <Checkbox className="min-h-11 shrink-0 py-0" label={<span className="text-small">Accept</span>} aria-label="Accept the tidied skills list" checked={accept.skills} onChange={(e) => set({ skills: e.target.checked })} />
          </div>
          <p className="text-small text-ink-2">Each skill once, cased as it&apos;s usually written, the most relevant first. Nothing is taken off.</p>
          <ChipList className="mt-2">
            {p.skills.after.map((name) => (
              <Chip key={name} variant={p.skills!.added.includes(name) ? "mint" : "outline"}>
                {p.skills!.added.includes(name) ? `+ ${name}` : name}
              </Chip>
            ))}
          </ChipList>
        </section>
      ) : null}
      {p.unused.length ? <p className="mt-3 text-small text-ink-2">Not worked in, because no line fitted them: {p.unused.join(", ")}.</p> : null}
    </>
  );
}

/** 15 Dec (M49): "Improve with Luna", one step at a time (`ImproveView`): the keywords to work in —
 *  the ones the CV backs, kept by default, and the gaps, ticked only where true — then Luna working,
 *  then each changed line before and after to accept or reject. The dialog saves nothing: `onStage`
 *  puts the accepted changes into the editor's draft, and "Update CV" saves. */
export function ImproveDialog({
  view,
  cv,
  edited,
  onChange,
  onImprove,
  onStage,
  onCancel,
}: {
  view: ImproveView;
  cv: MasterCV;
  /** The draft has unsaved changes: Luna works from the saved CV. */
  edited: boolean;
  onChange: (v: ImproveView) => void;
  onImprove: (v: Extract<ImproveView, { step: "keywords" | "failed" }>) => void;
  onStage: (v: Review) => void;
  onCancel: () => void;
}) {
  const cancel = (
    <Button variant="secondary" onClick={onCancel}>
      Cancel
    </Button>
  );

  if (view.step === "loading" || view.step === "working") {
    return (
      <Dialog
        open
        onClose={onCancel}
        title={TITLE}
        footer={
          <>
            {cancel}
            <Button busy disabled>
              {view.step === "loading" ? "Next" : "Improve my CV"}
            </Button>
          </>
        }
      >
        <p role="status" className="flex items-center gap-2 text-[15px] text-ink-2">
          <Spinner /> {view.step === "loading" ? "Finding the keywords your jobs ask for…" : "Luna is improving your CV. This can take up to a minute…"}
        </p>
      </Dialog>
    );
  }

  if (view.step === "unavailable") {
    return (
      <Dialog open onClose={onCancel} title={TITLE} footer={cancel}>
        <p role="alert" className="border-2 border-edge bg-mint-50 px-4 py-3 text-small text-ink-2">
          Couldn&apos;t load your keywords. {view.message}
        </p>
      </Dialog>
    );
  }

  if (view.step === "failed") {
    return (
      <Dialog
        open
        onClose={onCancel}
        title={TITLE}
        footer={
          <>
            <Button variant="secondary" onClick={() => onChange({ step: "keywords", words: view.words, ticked: view.ticked, skip: view.skip })}>
              Back
            </Button>
            <Button onClick={() => onImprove(view)}>Try again</Button>
          </>
        }
      >
        <p role="alert" className="border-2 border-edge bg-mint-50 px-4 py-3 text-small text-ink-2">
          Luna couldn&apos;t improve your CV this time. {view.message}
        </p>
        <p className="mt-3 text-[15px]">Your choices are kept: try again, or go back and change them.</p>
      </Dialog>
    );
  }

  if (view.step === "review") {
    const n = acceptedCount(view.proposal, view.accept);
    const total = acceptedCount(view.proposal, acceptAllOf(view.proposal));
    return (
      <Dialog
        open
        onClose={onCancel}
        size="lg"
        title={TITLE}
        description="Check each change. Accepted ones go into your draft; nothing is saved until you press Update CV."
        footer={
          total ? (
            <>
              {cancel}
              <Button variant="secondary" disabled={n === total} onClick={() => onChange({ ...view, accept: acceptAllOf(view.proposal) })}>
                Accept all
              </Button>
              <Button disabled={!n} onClick={() => onStage(view)}>
                Stage {n} accepted
              </Button>
            </>
          ) : (
            <Button onClick={onCancel}>Close</Button>
          )
        }
      >
        <ReviewList view={view} cv={cv} onChange={onChange} />
      </Dialog>
    );
  }

  // The keywords to work in.
  const { words, ticked, skip } = view;
  return (
    <Dialog
      open
      onClose={onCancel}
      size="lg"
      title={TITLE}
      description="Luna makes every line shorter and leads with what you did, working in keywords your jobs ask for — only ones your CV backs or you tick below. You check each change before anything goes in your draft."
      footer={
        <>
          {cancel}
          <Button onClick={() => onImprove(view)}>Improve my CV</Button>
        </>
      }
    >
      {edited ? (
        <p className="mb-4 rounded-control bg-amber-50 px-3 py-2 text-small text-amber-700" role="status">
          Luna works from your saved CV. Lines you&apos;ve changed since aren&apos;t touched.
        </p>
      ) : null}
      {!words.jobs ? <p className="mb-4 text-[15px]">No scored jobs yet, so there are no keywords to work in: Luna will just tighten your lines.</p> : null}

      {words.backed.length ? (
        <fieldset>
          <legend className="text-[15px] font-semibold">Keywords your CV already shows</legend>
          <p className="mt-0.5 text-small text-ink-2">Luna works these in where they fit. Untick any you&apos;d rather leave out.</p>
          <ul className="mt-2 space-y-1">
            {words.backed.map((t) => (
              <li key={t.term}>
                <Checkbox
                  className="min-h-11"
                  label={
                    <>
                      {t.term} <span className="font-normal text-ink-2">· {jobs(t.jobs)} ask for it</span>
                    </>
                  }
                  description={t.status === "quick_win" ? `Shown in: ${t.where}` : t.where}
                  checked={!skip.includes(t.term)}
                  onChange={(e) => onChange({ ...view, skip: toggled(skip, t.term, !e.target.checked) })}
                />
              </li>
            ))}
          </ul>
        </fieldset>
      ) : null}

      {words.gaps.length ? (
        <fieldset className={cn(words.backed.length > 0 && "mt-5 border-t border-line pt-4")}>
          <legend className="text-[15px] font-semibold">Tick only skills that are true for you</legend>
          <p className="mt-0.5 text-small text-ink-2">Your jobs ask for these and your CV doesn&apos;t show them. Luna adds a ticked one to your skills, and to a line only where that work used it.</p>
          <ul className="mt-2 grid gap-x-4 sm:grid-cols-2">
            {words.gaps.map((g) => (
              <li key={g.term}>
                <Checkbox
                  className="min-h-11"
                  label={
                    <>
                      {g.term} <span className="font-normal text-ink-2">· {jobs(g.jobs)}</span>
                    </>
                  }
                  checked={ticked.includes(g.term)}
                  onChange={(e) => onChange({ ...view, ticked: toggled(ticked, g.term, e.target.checked) })}
                />
              </li>
            ))}
          </ul>
        </fieldset>
      ) : null}
    </Dialog>
  );
}

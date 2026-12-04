"use client";

import { MoreHorizontal } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type DragEvent, type FormEvent } from "react";
import { ALLOWED, STATUS_LABEL } from "@/lib/applications";
import { coverageLabel } from "@/lib/atsCoverage";
import { employerLine, formatAgo, formatDate, formatLocation, formatTime, locationTitle } from "@/lib/format";
import type { ApplicationListItem, ApplicationStatus } from "@/lib/types";
import { Button } from "@/lib/ui/Button";
import { cn } from "@/lib/ui/cn";
import { Input, Label, Select, Textarea } from "@/lib/ui/Field";
import { Menu } from "@/lib/ui/Menu";
import { ProgressBar } from "@/lib/ui/ProgressSteps";
import { dateInput, daysFrom, followsUp, fromInputs, interviews, isOverdue, moveTargets, relDay, timeInput } from "./board";

export type Patch = { notes?: string; followUpAt?: string | null; submittedAt?: string; interviewAt?: string | null };

/** What a card (or a list row) can ask the board to do. */
export type CardActions = {
  /** Start a move: the board asks what it needs to (a date, a reason, a confirm) and makes it. */
  move: (app: ApplicationListItem, to: ApplicationStatus) => void;
  patch: (app: ApplicationListItem, patch: Patch, message: string) => Promise<boolean>;
};

export type Editing = "note" | "applied" | "followUp" | "interview" | null;

export const hasPack = (app: ApplicationListItem) => app.status !== "drafting" && app.status !== "changes_requested";

const short = { day: "numeric", month: "short" } as const;
const withDay = { weekday: "short", day: "numeric", month: "short" } as const;

/** Moves that open a dialog first carry an ellipsis. */
const moveLabel = (to: ApplicationStatus) => (to === "offer" ? STATUS_LABEL[to] : `${STATUS_LABEL[to]}…`);

/** The card's "Move to…": the keyboard and screen-reader path for everything a drag can do. */
export function MoveSelect({ app, actions, className }: { app: ApplicationListItem; actions: CardActions; className?: string }) {
  const options = moveTargets(app.status).filter((s) => s !== "discarded");
  if (!options.length) return null;
  return (
    <Select
      aria-label={`Move ${app.job.title} at ${app.job.company}`}
      value=""
      onChange={(e) => e.target.value && actions.move(app, e.target.value as ApplicationStatus)}
      className={cn("min-h-9 py-1 text-[13px] pointer-coarse:min-h-11", className)}
    >
      <option value="">Move to…</option>
      {options.map((s) => (
        <option key={s} value={s}>
          {moveLabel(s)}
        </option>
      ))}
    </Select>
  );
}

/** Everything else on a card: open, mark submitted, a note, the dates, discard. */
export function ActionsMenu({ app, actions, onEdit }: { app: ApplicationListItem; actions: CardActions; onEdit: (e: Editing) => void }) {
  const router = useRouter();
  const items: { label: string; onSelect: () => void }[] = [];
  if (hasPack(app)) items.push({ label: "Open the pack", onSelect: () => router.push(`/review/${app.id}`) });
  if (app.job.applyUrl) items.push({ label: "Open the job ad", onSelect: () => window.open(app.job.applyUrl!, "_blank", "noopener,noreferrer") });
  if (app.status === "approved") items.push({ label: "Mark submitted…", onSelect: () => actions.move(app, "submitted") });
  items.push({ label: app.notes ? "Edit the note" : "Add a note", onSelect: () => onEdit("note") });
  if (followsUp(app.status)) items.push({ label: app.followUpAt ? "Change the follow-up" : "Set a follow-up", onSelect: () => onEdit("followUp") });
  if (interviews(app.status))
    items.push({ label: app.interviewAt ? "Change the interview date" : "Set the interview date", onSelect: () => onEdit("interview") });
  if (app.submittedAt) items.push({ label: "Change the applied date", onSelect: () => onEdit("applied") });
  if (ALLOWED[app.status].includes("discarded"))
    items.push({ label: app.status === "drafting" ? "Cancel the draft…" : "Discard…", onSelect: () => actions.move(app, "discarded") });
  return (
    <Menu
      label={`Actions for ${app.job.title}`}
      items={items}
      trigger={({ open, toggle, id }) => (
        <button
          type="button"
          onClick={toggle}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-controls={open ? id : undefined}
          aria-label={`Actions for ${app.job.title} at ${app.job.company}`}
          className="-m-1.5 inline-flex size-9 shrink-0 items-center justify-center rounded-control text-ink-2 hover:bg-mint-100 hover:text-ink pointer-coarse:size-11"
        >
          <MoreHorizontal className="size-4" aria-hidden="true" />
        </button>
      )}
    />
  );
}

const DATE_FIELDS = ["applied", "followUp", "interview"] as const;

/** Whether a card shows that date line: the dates that apply at its stage, and a prompt for the
 *  interview date once it is at Interview. */
export function showsDate(app: ApplicationListItem, field: (typeof DATE_FIELDS)[number]): boolean {
  if (field === "applied") return !!app.submittedAt;
  if (field === "followUp") return followsUp(app.status) && !!app.followUpAt;
  return interviews(app.status) && (!!app.interviewAt || app.status === "interview");
}

const FIELD_LABEL: Record<Exclude<Editing, "note" | null>, string> = { applied: "Applied on", followUp: "Follow up on", interview: "Interview" };

/** One of the card's dates, shown as text that opens its own editor in place (TRK-02/04). */
export function DateText({ app, field, onEdit, prefix = true }: { app: ApplicationListItem; field: "applied" | "followUp" | "interview"; onEdit: (e: Editing) => void; prefix?: boolean }) {
  const now = Date.now();
  const btn = "text-left underline-offset-2 hover:underline focus-visible:underline";
  if (field === "applied") {
    if (!app.submittedAt) return prefix ? null : <span className="text-ink-2">—</span>;
    return (
      <button type="button" className={btn} onClick={() => onEdit("applied")} aria-label={`Applied ${formatDate(app.submittedAt, short)}: change`}>
        {prefix ? "Applied " : ""}
        {formatDate(app.submittedAt, short)}
      </button>
    );
  }
  if (field === "followUp") {
    if (!followsUp(app.status) || !app.followUpAt) return prefix ? null : <span className="text-ink-2">—</span>;
    const overdue = isOverdue(app, now);
    const days = daysFrom(app.followUpAt, now);
    return (
      <button type="button" className={cn(btn, overdue && "font-semibold text-amber-700")} onClick={() => onEdit("followUp")}>
        {prefix ? (overdue ? "Follow-up overdue " : "Follow up ") : ""}
        {formatDate(app.followUpAt, withDay)}
        {overdue || (days >= 0 && days <= 6) ? <span className="font-normal"> · {relDay(days)}</span> : null}
      </button>
    );
  }
  if (!interviews(app.status)) return prefix ? null : <span className="text-ink-2">—</span>;
  if (!app.interviewAt)
    return app.status === "interview" ? (
      <button type="button" className={cn(btn, "text-forest-700")} onClick={() => onEdit("interview")}>
        Set the interview date
      </button>
    ) : prefix ? null : (
      <span className="text-ink-2">—</span>
    );
  const days = daysFrom(app.interviewAt, Date.now());
  return (
    <button type="button" className={cn(btn, days >= 0 && days <= 6 && "font-semibold text-forest-700")} onClick={() => onEdit("interview")}>
      {prefix ? "Interview " : ""}
      {formatDate(app.interviewAt, withDay)}, {formatTime(app.interviewAt)}
    </button>
  );
}

/** The editor a date or the note opens, in place. */
export function InlineEditor({ app, editing, actions, onDone }: { app: ApplicationListItem; editing: Exclude<Editing, null>; actions: CardActions; onDone: () => void }) {
  const initial = editing === "applied" ? app.submittedAt : editing === "followUp" ? app.followUpAt : editing === "interview" ? app.interviewAt : undefined;
  const [date, setDate] = useState(dateInput(initial));
  const [time, setTime] = useState(editing === "interview" ? timeInput(initial) : "");
  const [notes, setNotes] = useState(app.notes ?? "");
  const [busy, setBusy] = useState(false);
  const id = `${app.id}-${editing}`;

  const save = async (patch: Patch, message: string) => {
    setBusy(true);
    const ok = await actions.patch(app, patch, message);
    setBusy(false);
    if (ok) onDone();
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (editing === "note") return save({ notes: notes.trim() }, "Note saved.");
    const at = fromInputs(date, time);
    if (editing === "applied") return at ? save({ submittedAt: at }, `Applied date set to ${formatDate(at, short)}.`) : undefined;
    if (editing === "followUp") return save({ followUpAt: at }, at ? `Follow-up set for ${formatDate(at, withDay)}.` : "Follow-up cleared.");
    return save({ interviewAt: at }, at ? `Interview set for ${formatDate(at, withDay)}.` : "Interview date cleared.");
  };
  const clear = () =>
    editing === "followUp" ? save({ followUpAt: null }, "Follow-up cleared.") : save({ interviewAt: null }, "Interview date cleared.");

  return (
    <form
      onSubmit={submit}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          onDone();
        }
      }}
      className="mt-2 space-y-2 border-t border-line pt-2"
    >
      {editing === "note" ? (
        <>
          <Label htmlFor={id} className="text-small">
            Note
          </Label>
          <Textarea id={id} rows={3} autoFocus className="min-h-0 text-[14px]" value={notes} onChange={(e) => setNotes(e.target.value)} maxLength={4000} />
        </>
      ) : (
        <>
          <Label htmlFor={id} className="text-small">
            {FIELD_LABEL[editing]}
          </Label>
          <div className="flex flex-wrap gap-2">
            <Input
              id={id}
              type="date"
              autoFocus
              required={editing === "applied"}
              max={editing === "applied" ? dateInput(new Date().toISOString()) : undefined}
              value={date}
              onChange={(e) => setDate(e.target.value)}
              className="min-h-9 w-auto min-w-0 flex-1 py-1 text-[14px] pointer-coarse:min-h-11"
            />
            {editing === "interview" ? (
              <Input
                type="time"
                aria-label="Interview time"
                value={time}
                onChange={(e) => setTime(e.target.value)}
                className="min-h-9 w-auto py-1 text-[14px] pointer-coarse:min-h-11"
              />
            ) : null}
          </div>
        </>
      )}
      <div className="flex flex-wrap gap-1.5">
        <Button type="submit" busy={busy} className="min-h-9 px-3 text-[14px] pointer-coarse:min-h-11">
          Save
        </Button>
        {(editing === "followUp" && app.followUpAt) || (editing === "interview" && app.interviewAt) ? (
          <Button type="button" variant="ghost" onClick={clear} className="min-h-9 px-3 text-[14px] pointer-coarse:min-h-11">
            Clear
          </Button>
        ) : null}
        <Button type="button" variant="ghost" onClick={onDone} className="min-h-9 px-3 text-[14px] pointer-coarse:min-h-11">
          Cancel
        </Button>
      </div>
    </form>
  );
}

const DRAFT_STEP: Record<string, string> = { cv: "tailoring the CV", letter: "writing the letter", ats: "the ATS check", answers: "the answers" };

/** A compact card: what it is, how well it fits, its dates, and its actions. Dragged by the whole card. */
export function TrackerCard({
  app,
  actions,
  dragging,
  onDragStart,
  onDragEnd,
}: {
  app: ApplicationListItem;
  actions: CardActions;
  dragging: boolean;
  onDragStart: (e: DragEvent<HTMLLIElement>) => void;
  onDragEnd: () => void;
}) {
  const [editing, setEditing] = useState<Editing>(null);
  const drafting = app.status === "drafting" || app.status === "changes_requested";
  const ats = coverageLabel(app.coverage, app.coverageUnmeasured);
  const dates = DATE_FIELDS.filter((f) => showsDate(app, f));

  return (
    <li
      id={`card-${app.id}`}
      tabIndex={-1}
      draggable={!editing}
      onDragStart={onDragStart}
      onDragEnd={onDragEnd}
      className={cn(
        "rounded-control border border-line bg-surface p-3 shadow-card [overflow-wrap:anywhere] focus-visible:outline-2 focus-visible:outline-forest-700",
        !editing && "cursor-grab active:cursor-grabbing",
        dragging && "opacity-40",
      )}
    >
      <div className="flex items-start gap-2">
        <h3 className="min-w-0 flex-1 text-[14px] leading-snug font-bold">
          {hasPack(app) ? (
            <Link href={`/review/${app.id}`} className="hover:text-forest-700" draggable={false}>
              {app.job.title}
            </Link>
          ) : (
            app.job.title
          )}
        </h3>
        <ActionsMenu app={app} actions={actions} onEdit={setEditing} />
      </div>
      <p className="text-[13px] leading-snug text-ink-2">
        {employerLine(app.job)} · <span title={locationTitle(app.job)}>{formatLocation(app.job)}</span>
      </p>
      <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] text-ink-2 tabular-nums">
        <span>fit {app.job.fitTotal.toFixed(1)}</span>
        {ats ? <span title={ats.title}>· ATS {ats.title ? ats.text.toLowerCase() : ats.text}</span> : null}
        {drafting ? <span className="bg-amber-50 px-1.5 py-0.5 font-semibold text-amber-700">{STATUS_LABEL[app.status]}</span> : null}
        {app.fromSummary ? <span className="bg-amber-50 px-1.5 py-0.5 font-semibold text-amber-700">From a summary</span> : null}
      </p>

      {app.status === "drafting" && app.draft ? (
        <div className="mt-2 space-y-1">
          <ProgressBar value={app.draft.progress} label="Drafting progress" />
          <p className="text-[12px] text-ink-2">Now {DRAFT_STEP[app.draft.step] ?? "drafting"}</p>
        </div>
      ) : null}
      {app.status === "ready_for_review" ? (
        <Link href={`/review/${app.id}`} draggable={false} className="mt-1.5 inline-block text-[13px] font-semibold text-forest-700 underline underline-offset-2">
          Waiting for your review
        </Link>
      ) : null}
      {app.status === "approved" ? <p className="mt-1.5 text-[13px] text-ink-2">Approved {formatAgo(app.approvedAt)}. Apply on the employer&apos;s site, then mark it submitted.</p> : null}

      {dates.length ? (
        <div className="mt-1.5 flex flex-col items-start gap-0.5 text-[13px]">
          {dates.map((f) => (
            <DateText key={f} app={app} field={f} onEdit={setEditing} />
          ))}
        </div>
      ) : null}
      {app.notes && editing !== "note" ? (
        <button type="button" onClick={() => setEditing("note")} className="mt-1.5 line-clamp-2 w-full bg-mint-50 px-2 py-1 text-left text-[13px] text-ink" title="Edit the note">
          {app.notes}
        </button>
      ) : null}
      {editing ? <InlineEditor key={editing} app={app} editing={editing} actions={actions} onDone={() => setEditing(null)} /> : null}

      <div className="mt-2 flex empty:hidden">
        <MoveSelect app={app} actions={actions} />
      </div>
    </li>
  );
}

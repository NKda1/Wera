"use client";

import { useState } from "react";
import { STATUS_LABEL } from "@/lib/applications";
import type { ReasonCode } from "@/lib/api";
import type { ApplicationListItem, ApplicationStatus } from "@/lib/types";
import { Button, buttonClass } from "@/lib/ui/Button";
import { Dialog } from "@/lib/ui/Dialog";
import { Input, Label } from "@/lib/ui/Field";
import { ReasonDialog } from "@/lib/ui/ReasonDialog";
import Link from "next/link";
import { dateInput, fromInputs } from "./board";

/** A move that needs the person's say, or a detail, before it's made. */
export type Ask =
  | { step: "approve"; app: ApplicationListItem }
  | { step: "submit"; app: ApplicationListItem }
  | { step: "interview"; app: ApplicationListItem }
  | { step: "close"; app: ApplicationListItem; options: ApplicationStatus[] }
  | { step: "discard"; app: ApplicationListItem };

export const CONFIRM: Partial<Record<ApplicationStatus, string>> = {
  withdrawn: "Marks the application as withdrawn. You'll still see it under Closed.",
  rejected: "Moves it to Closed. Add a note about what you heard, if anything.",
};

export function MoveDialogs({
  ask,
  onClose,
  onApprove,
  onMove,
}: {
  ask: Ask | undefined;
  onClose: () => void;
  onApprove: (app: ApplicationListItem) => void;
  onMove: (app: ApplicationListItem, to: ApplicationStatus, extra?: { submittedAt?: string; interviewAt?: string; reasonCode?: ReasonCode; reason?: string }) => void;
}) {
  if (!ask) return null;
  const { app } = ask;
  const done = (fn: () => void) => () => {
    onClose();
    fn();
  };

  if (ask.step === "approve")
    return (
      <Dialog
        open
        onClose={onClose}
        size="sm"
        title={`Approve the pack for ${app.job.company}?`}
        description="Approving says the tailored CV and cover letter are ready to send. You apply on the employer's site yourself; WERA never submits anything."
        footer={
          <>
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Link href={`/review/${app.id}`} className={buttonClass("secondary")}>
              Open the pack
            </Link>
            <Button onClick={done(() => onApprove(app))}>Approve</Button>
          </>
        }
      >
        {app.fromSummary ? (
          <p className="bg-amber-50 px-3 py-2 text-small text-amber-700">
            This pack was drafted from a short summary of the ad, so its CV and ATS check are weak. Open it to find or paste the full ad first.
          </p>
        ) : null}
      </Dialog>
    );

  if (ask.step === "submit") return <SubmitDialog app={app} onClose={onClose} onMove={onMove} />;
  if (ask.step === "interview") return <InterviewDialog app={app} onClose={onClose} onMove={onMove} />;

  if (ask.step === "discard") {
    if (app.status === "drafting")
      return (
        <Dialog
          open
          onClose={onClose}
          size="sm"
          title={`Cancel the draft for ${app.job.company}?`}
          description="Drafting stops, the pack is deleted, and the job goes back to your shortlist."
          footer={
            <>
              <Button variant="secondary" onClick={onClose}>
                Keep drafting
              </Button>
              <Button variant="danger" onClick={done(() => onMove(app, "discarded"))}>
                Cancel the draft
              </Button>
            </>
          }
        />
      );
    return (
      <ReasonDialog
        title="Discard this pack?"
        description="The job is marked rejected and this pack is deleted. Your master CV isn't touched. A reason is optional; WERA learns from it, as from a reject."
        action="Discard"
        danger
        onClose={onClose}
        onConfirm={(reasonCode, reason) => {
          onClose();
          onMove(app, "discarded", { reasonCode, reason });
        }}
      />
    );
  }

  const [only] = ask.options;
  return (
    <Dialog
      open
      onClose={onClose}
      size="sm"
      title={ask.options.length > 1 ? `Close ${app.job.company}?` : `Move ${app.job.company} to ${STATUS_LABEL[only].toLowerCase()}?`}
      description={ask.options.length > 1 ? "Did they turn it down, or did you withdraw? Either way it moves to Closed." : CONFIRM[only]}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          {ask.options.length > 1 ? (
            <>
              <Button variant="secondary" onClick={done(() => onMove(app, "withdrawn"))}>
                I withdrew
              </Button>
              <Button onClick={done(() => onMove(app, "rejected"))}>They said no</Button>
            </>
          ) : (
            <Button onClick={done(() => onMove(app, only))}>Move</Button>
          )}
        </>
      }
    />
  );
}

/** "Mark submitted": the day they applied, today unless they say otherwise (TRK-02). */
function SubmitDialog({ app, onClose, onMove }: { app: ApplicationListItem; onClose: () => void; onMove: Parameters<typeof MoveDialogs>[0]["onMove"] }) {
  const today = dateInput(new Date().toISOString());
  const [date, setDate] = useState(today);
  const at = fromInputs(date);
  const late = !!date && date > today;
  return (
    <Dialog
      open
      onClose={onClose}
      size="sm"
      title={`Mark ${app.job.company} submitted?`}
      description="When did you apply? WERA sets a follow-up for a week after it; you can change it on the card."
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button
            disabled={!at || late}
            onClick={() => {
              onClose();
              onMove(app, "submitted", { submittedAt: at! });
            }}
          >
            Mark submitted
          </Button>
        </>
      }
    >
      <Label htmlFor="applied-on">Applied on</Label>
      <Input id="applied-on" type="date" max={today} value={date} onChange={(e) => setDate(e.target.value)} invalid={late} />
      {late ? <p className="mt-1.5 text-small text-red-700">The applied date can&apos;t be in the future.</p> : null}
    </Dialog>
  );
}

/** Moving to Interview asks for the date, if they have it (TRK-04). */
function InterviewDialog({ app, onClose, onMove }: { app: ApplicationListItem; onClose: () => void; onMove: Parameters<typeof MoveDialogs>[0]["onMove"] }) {
  const [date, setDate] = useState(dateInput(app.interviewAt));
  const [time, setTime] = useState("");
  return (
    <Dialog
      open
      onClose={onClose}
      size="sm"
      title={`Move ${app.job.company} to interview?`}
      description="Add the date if you have it: it shows on the card and under Due this week."
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button
            onClick={() => {
              onClose();
              const at = fromInputs(date, time);
              onMove(app, "interview", at ? { interviewAt: at } : undefined);
            }}
          >
            Move to interview
          </Button>
        </>
      }
    >
      <div className="flex flex-wrap gap-3">
        <div className="min-w-40 flex-1">
          <Label htmlFor="interview-on">Interview date (optional)</Label>
          <Input id="interview-on" type="date" value={date} onChange={(e) => setDate(e.target.value)} />
        </div>
        <div className="w-32">
          <Label htmlFor="interview-time">Time</Label>
          <Input id="interview-time" type="time" value={time} onChange={(e) => setTime(e.target.value)} disabled={!date} />
        </div>
      </div>
    </Dialog>
  );
}

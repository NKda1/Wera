"use client";

import { useId } from "react";
import type { HaveView } from "@/lib/upskills";
import { Button, Spinner } from "./Button";
import { Dialog } from "./Dialog";
import { Help, Label, Select, Textarea } from "./Field";

/** "I have this" for a skill the CV doesn't show (4 Dec, M7; shared in M11 by the Upskills AI
 *  summary and the master CV's strength card). One step at a time (`HaveView`): "Do you have X?",
 *  Luna writing, then her line to edit with the role to put it under — or, when the line failed,
 *  the skill alone. The dialog saves nothing itself: `onSave` gets the line as edited and the role,
 *  `onSkillOnly` just the skill, `onCancel` nothing. The term and the roles come in `view`.
 *
 *  `note` is shown under the title before a save (the re-score note, on Upskills); `saveHelp` says
 *  what Save does where the dialog is used. */
export function HaveSkillDialog({
  view,
  note,
  busy,
  saveHelp,
  onChange,
  onYes,
  onSave,
  onSkillOnly,
  onCancel,
}: {
  view?: HaveView;
  note?: string;
  busy: boolean;
  saveHelp?: (term: string) => string;
  onChange: (v: HaveView) => void;
  onYes: (term: string) => void;
  onSave: (line: string, roleId: string) => void;
  onSkillOnly: () => void;
  onCancel: () => void;
}) {
  const id = useId();
  const term = view?.term ?? "";
  const cancel = (
    <Button variant="secondary" onClick={onCancel}>
      Cancel
    </Button>
  );
  const skillOnly = (
    <Button variant="secondary" busy={busy && view?.step === "failed"} disabled={busy} onClick={onSkillOnly}>
      Add skill only
    </Button>
  );
  if (!view) return <Dialog open={false} onClose={onCancel} title="" />;
  if (view.step === "ask" || view.step === "writing") {
    return (
      <Dialog
        open
        onClose={onCancel}
        size="sm"
        title={`Do you have ${term}?`}
        footer={
          <>
            {cancel}
            <Button busy={view.step === "writing"} disabled={view.step === "writing"} onClick={() => onYes(term)}>
              Yes
            </Button>
          </>
        }
      >
        {view.step === "writing" ? (
          <p role="status" className="flex items-center gap-2 text-[15px] text-ink-2">
            <Spinner /> Luna is writing a line for your CV…
          </p>
        ) : (
          <p className="text-[15px]">
            Say yes if you&apos;ve used it. Luna suggests a line for your CV showing how, for you to edit, and nothing is saved until you press Save.
          </p>
        )}
      </Dialog>
    );
  }
  if (view.step === "failed") {
    return (
      <Dialog open onClose={onCancel} size="sm" title={`Add ${term} to your skills?`} description={note} footer={<>{cancel}{skillOnly}</>}>
        <p role="alert" className="border border-line bg-mint-50 px-4 py-3 text-small text-ink-2">
          Luna couldn&apos;t suggest a line this time. {view.message}
        </p>
        <p className="mt-3 text-[15px]">You can still add {term} to your skills, and write the line yourself on the CV screen.</p>
      </Dialog>
    );
  }
  return (
    <Dialog
      open
      onClose={onCancel}
      title={`A line for ${term}`}
      description={note}
      footer={
        <>
          {cancel}
          {skillOnly}
          <Button busy={busy} disabled={busy || !view.line.trim() || !view.roleId} onClick={() => onSave(view.line, view.roleId)}>
            Save
          </Button>
        </>
      }
    >
      <Label htmlFor={`${id}-line`}>Suggested line</Label>
      <Textarea id={`${id}-line`} value={view.line} onChange={(e) => onChange({ ...view, line: e.target.value })} aria-describedby={`${id}-help`} />
      <Help id={`${id}-help`}>
        Written by {view.model}. Edit it until it says what you really did.{" "}
        {saveHelp ? saveHelp(term) : `Save adds ${term} to your skills and this line to the role below.`}
      </Help>
      <Label htmlFor={`${id}-role`} className="mt-4">
        Role
      </Label>
      <Select id={`${id}-role`} value={view.roleId} onChange={(e) => onChange({ ...view, roleId: e.target.value })}>
        {view.roles.map((r) => (
          <option key={r.id} value={r.id}>
            {r.label}
          </option>
        ))}
      </Select>
    </Dialog>
  );
}

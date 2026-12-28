"use client";

import { useId } from "react";
import { entryOptions, formProblems, kindOf, quickCheck, TEXT_HINT, TEXT_MAX, type Staged, stagedFrom, type UpgradeForm, type UpgradeView } from "@/lib/cvUpgrade";
import { OTHER_SKILLS } from "@/lib/skillGroups";
import type { MasterCV, UpgradeKind } from "@/lib/types";
import { Button, Spinner } from "@/lib/ui/Button";
import { Dialog } from "@/lib/ui/Dialog";
import { Checkbox, FieldError, Help, Input, Label, Select, Textarea } from "@/lib/ui/Field";
import { cn } from "@/lib/ui/cn";
import { AddButton, DateField, IconButton } from "./fields";
import { LineChecks } from "./LineChecks";

const TITLES: Record<UpgradeKind, string> = {
  new_role: "Add a new role",
  add_to_role: "Add to a role",
  new_project: "Add a project",
  add_to_project: "Add to a project",
};

/** 7 Dec (M26): "Upgrade your CV", one step at a time (`UpgradeView`): the paragraph and where it
 *  goes, Luna writing, then her bullets and skills to edit — or the call failed. The dialog saves
 *  nothing: `onAdd` stages the reviewed lines into the editor's draft, and "Update CV" saves. */
export function UpgradeDialog({
  view,
  cv,
  onChange,
  onWrite,
  onAdd,
  onCancel,
}: {
  view: UpgradeView;
  cv: MasterCV;
  onChange: (v: UpgradeView) => void;
  onWrite: (form: UpgradeForm) => void;
  onAdd: (staged: Staged) => void;
  onCancel: () => void;
}) {
  const id = useId();
  const { form } = view;
  const title = TITLES[form.kind];
  const cancel = (
    <Button variant="secondary" onClick={onCancel}>
      Cancel
    </Button>
  );

  if (view.step === "writing") {
    return (
      <Dialog
        open
        onClose={onCancel}
        title={title}
        footer={
          <>
            {cancel}
            <Button busy disabled>
              Write my bullets
            </Button>
          </>
        }
      >
        <p role="status" className="flex items-center gap-2 text-[15px] text-ink-2">
          <Spinner /> Luna is writing your bullets…
        </p>
      </Dialog>
    );
  }

  if (view.step === "failed") {
    return (
      <Dialog
        open
        onClose={onCancel}
        title={title}
        footer={
          <>
            <Button variant="secondary" onClick={() => onChange({ step: "write", form })}>
              Back
            </Button>
            <Button onClick={() => onWrite(form)}>Try again</Button>
          </>
        }
      >
        <p role="alert" className="border-2 border-edge bg-mint-50 px-4 py-3 text-small text-ink-2">
          Luna couldn&apos;t write your bullets this time. {view.message}
        </p>
        <p className="mt-3 text-[15px]">Your paragraph is kept: try again, or go back and change it.</p>
      </Dialog>
    );
  }

  if (view.step === "review") {
    const staged = stagedFrom(view);
    const groups = [...new Set(cv.skills.map((s) => s.group?.trim()).filter((g): g is string => !!g && g !== OTHER_SKILLS))];
    const setBullet = (i: number, text: string) => onChange({ ...view, bullets: view.bullets.map((b, j) => (j === i ? text : b)) });
    const setSkill = (i: number, patch: Partial<(typeof view.skills)[number]>) => onChange({ ...view, skills: view.skills.map((s, j) => (j === i ? { ...s, ...patch } : s)) });
    return (
      <Dialog
        open
        onClose={onCancel}
        size="lg"
        title={title}
        description="Edit each line until it says what you really did. Add to CV puts them in your draft; nothing is saved until you press Update CV."
        footer={
          <>
            <Button variant="secondary" onClick={() => onChange({ step: "write", form })}>
              Back
            </Button>
            <Button disabled={!staged.bullets.length && !staged.skills.length} onClick={() => onAdd(staged)}>
              Add to CV
            </Button>
          </>
        }
      >
        <h3 className="text-[15px] font-semibold">Lines</h3>
        <ul className="mt-2 space-y-3">
          {view.bullets.map((b, i) => (
            <li key={i} className="rounded-control bg-mint-50 p-3">
              <div className="flex items-start gap-2">
                <Textarea
                  aria-label={`Line ${i + 1}`}
                  aria-describedby={`checks-upgrade-${i}`}
                  rows={2}
                  className="min-h-0 flex-1"
                  value={b}
                  onChange={(e) => setBullet(i, e.target.value)}
                />
                <IconButton label={`Remove line ${i + 1}`} onClick={() => onChange({ ...view, bullets: view.bullets.filter((_, j) => j !== i) })} />
              </div>
              <LineChecks id={`upgrade-${i}`} check={quickCheck(b)} edited={false} />
            </li>
          ))}
        </ul>
        <AddButton onClick={() => onChange({ ...view, bullets: [...view.bullets, ""] })}>Add a line</AddButton>

        {view.skills.length ? (
          <fieldset className="mt-5 border-t border-line pt-4">
            <legend className="sr-only">Skills</legend>
            <h3 className="text-[15px] font-semibold">Skills it shows</h3>
            <p className="mt-0.5 text-small text-ink-2">Untick any you don&apos;t want on your skills list.</p>
            <ul className="mt-2 space-y-2">
              {view.skills.map((s, i) => {
                const options = [...new Set([...groups, ...(s.group && s.group !== OTHER_SKILLS ? [s.group] : [])])];
                return (
                  <li key={s.name} className="grid items-center gap-2 sm:grid-cols-[minmax(0,1fr)_220px]">
                    <Checkbox label={s.name} checked={s.keep} onChange={(e) => setSkill(i, { keep: e.target.checked })} />
                    {groups.length ? (
                      <Select aria-label={`Group for ${s.name}`} value={s.group ?? OTHER_SKILLS} disabled={!s.keep} onChange={(e) => setSkill(i, { group: e.target.value })}>
                        {options.map((g) => (
                          <option key={g} value={g}>
                            {g}
                          </option>
                        ))}
                        <option value={OTHER_SKILLS}>{OTHER_SKILLS}</option>
                      </Select>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          </fieldset>
        ) : null}
      </Dialog>
    );
  }

  // The paragraph, and where it goes.
  const errors = view.errors ?? {};
  const set = (patch: Partial<UpgradeForm>) => onChange({ ...view, form: { ...form, ...patch }, errors: undefined });
  const project = kindOf(form.kind) === "projects";
  const adding = form.kind === "add_to_role" || form.kind === "add_to_project";
  const options = entryOptions(cv, kindOf(form.kind));
  const present = form.end === "present";
  const length = form.text.trim().length;
  const write = () => {
    const problems = formProblems(form);
    if (Object.keys(problems).length) onChange({ ...view, errors: problems });
    else onWrite(form);
  };
  return (
    <Dialog
      open
      onClose={onCancel}
      size="lg"
      title={title}
      description="Write it the way you'd tell a friend. Luna turns it into short CV lines and picks out the skills; you check them before anything goes on your CV."
      footer={
        <>
          {cancel}
          <Button onClick={write}>Write my bullets</Button>
        </>
      }
    >
      {adding ? (
        <div>
          <Label htmlFor={`${id}-role`}>{project ? "Project" : "Role"}</Label>
          <Select id={`${id}-role`} value={form.roleId} onChange={(e) => set({ roleId: e.target.value })}>
            {options.map((o) => (
              <option key={o.id} value={o.id}>
                {o.label}
              </option>
            ))}
          </Select>
          <FieldError>{errors.roleId}</FieldError>
        </div>
      ) : (
        <div className="@container">
          <div className="grid gap-3 @lg:grid-cols-2">
            <div>
              <Label htmlFor={`${id}-title`}>{project ? "Your role" : "Title"}</Label>
              <Input id={`${id}-title`} value={form.title} onChange={(e) => set({ title: e.target.value })} invalid={!!errors.title} placeholder={project ? "Builder, maintainer…" : "Data Analyst"} />
              <FieldError>{errors.title}</FieldError>
            </div>
            <div>
              <Label htmlFor={`${id}-org`}>{project ? "Project" : "Organisation"}</Label>
              <Input id={`${id}-org`} value={form.org} onChange={(e) => set({ org: e.target.value })} invalid={!!errors.org} />
              <FieldError>{errors.org}</FieldError>
            </div>
            <div>
              <Label htmlFor={`${id}-location`}>Location</Label>
              <Input id={`${id}-location`} value={form.location} onChange={(e) => set({ location: e.target.value })} placeholder="Optional" />
            </div>
            <div className="@container">
              <div className="grid gap-3 @xs:grid-cols-2">
                <DateField id={`${id}-start`} label={project ? "Start (optional)" : "Start"} value={form.start} invalid={!!errors.start} onChange={(v) => set({ start: v })} />
                <div>
                  <DateField
                    id={`${id}-end`}
                    label={project ? "End (optional)" : "End"}
                    value={present ? "" : form.end}
                    disabled={present}
                    invalid={!!errors.end}
                    onChange={(v) => set({ end: v })}
                  />
                  {project ? null : (
                    <Checkbox
                      className="mt-1"
                      label={<span className="text-small font-normal">Present</span>}
                      checked={present}
                      onChange={(e) => set({ end: e.target.checked ? "present" : "" })}
                    />
                  )}
                </div>
              </div>
              <FieldError>{errors.start}</FieldError>
              <FieldError>{errors.end}</FieldError>
            </div>
          </div>
        </div>
      )}

      <Label htmlFor={`${id}-text`} className="mt-5">
        {adding ? "What you left out" : "What you did there"}
      </Label>
      <Textarea
        id={`${id}-text`}
        rows={9}
        value={form.text}
        maxLength={TEXT_MAX}
        invalid={!!errors.text}
        aria-describedby={`${id}-hint ${id}-count`}
        onChange={(e) => set({ text: e.target.value })}
      />
      <div className="mt-1 flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
        <Help id={`${id}-hint`} className="min-w-0 flex-1">
          {TEXT_HINT}
        </Help>
        <span id={`${id}-count`} className={cn("shrink-0 text-small tabular-nums", length > TEXT_MAX ? "text-red-700" : "text-ink-2")}>
          {length.toLocaleString("en-GB")} / {TEXT_MAX.toLocaleString("en-GB")}
        </span>
      </div>
      <FieldError>{errors.text}</FieldError>
    </Dialog>
  );
}

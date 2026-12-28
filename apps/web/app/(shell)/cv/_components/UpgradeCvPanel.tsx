"use client";

import { Briefcase, Eye, FolderOpen, FolderPlus, ListPlus, type LucideIcon, Sparkles } from "lucide-react";
import { hasLines } from "@/lib/cvImprove";
import { changeKey, stagedSummary, type StagedChange } from "@/lib/cvUpgrade";
import type { MasterCV, UpgradeKind } from "@/lib/types";
import { Button } from "@/lib/ui/Button";
import { cn } from "@/lib/ui/cn";
import { IconButton } from "./fields";

const STARTS: { kind: UpgradeKind; label: string; hint: string; icon: LucideIcon }[] = [
  { kind: "new_role", label: "Add a new role", hint: "A job, internship or placement", icon: Briefcase },
  { kind: "add_to_role", label: "Add to a role", hint: "Something you left out of one", icon: ListPlus },
  { kind: "new_project", label: "Add a project", hint: "Side project, coursework, volunteering", icon: FolderPlus },
  { kind: "add_to_project", label: "Add to a project", hint: "Something you left out of one", icon: FolderOpen },
];

/** 7 Dec (M26): the main way to change the master CV. Four starts, each a paragraph in the person's
 *  own words that Luna writes up as lines (`UpgradeDialog`); what's staged in the draft, each with a
 *  remove; and the page's two actions — Preview CV, and Update CV (the editor's one save).
 *  15 Dec (M49): and "Improve with Luna" beside them — every line shorter and stronger, with the
 *  keywords the person's jobs ask for (`ImproveDialog`). */
export function UpgradeCvPanel({
  cv,
  changes,
  dirty,
  saving,
  status,
  onStart,
  onImprove,
  onRemove,
  onPreview,
  onUpdate,
}: {
  cv: MasterCV;
  changes: StagedChange[];
  dirty: boolean;
  saving: boolean;
  status: string;
  onStart: (kind: UpgradeKind) => void;
  onImprove: () => void;
  onRemove: (index: number) => void;
  onPreview: () => void;
  onUpdate: () => void;
}) {
  const improvable = hasLines(cv);
  const none: Partial<Record<UpgradeKind, string>> = {
    ...(cv.experience.length ? {} : { add_to_role: "No roles on your CV yet" }),
    ...(cv.projects.length ? {} : { add_to_project: "No projects on your CV yet" }),
  };
  return (
    <section aria-labelledby="upgrade-title" className="mt-6 border-2 border-edge bg-surface shadow-hard-lg px-5 py-5 sm:px-6">
      <h2 id="upgrade-title" className="text-[22px] font-bold tracking-[-0.015em]">
        Upgrade your CV
      </h2>
      <p className="mt-1 max-w-2xl text-small text-ink-2">
        Tell Luna about work your CV doesn&apos;t show yet, in your own words. She writes it up as short lines that lead with the result, and picks out the skills; you check them,
        then Update CV saves a new version.
      </p>

      <ul className="mt-4 grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
        {STARTS.map(({ kind, label, hint, icon: Icon }) => {
          const off = none[kind];
          return (
            <li key={kind}>
              <button
                type="button"
                disabled={!!off}
                onClick={() => onStart(kind)}
                aria-describedby={`upgrade-${kind}-hint`}
                className={cn(
                  "flex min-h-11 w-full items-start gap-3 border-2 border-edge bg-surface px-4 py-3 text-left shadow-hard-sm transition-[translate,box-shadow,background-color]",
                  "hover:-translate-x-px hover:-translate-y-px hover:bg-mint-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-forest-700 motion-reduce:translate-none motion-reduce:hover:translate-none",
                  // 20 Dec: unavailable is flat and grey at full strength, its reason in the hint below.
                  "disabled:cursor-not-allowed disabled:translate-none disabled:border-ink-2 disabled:bg-line disabled:shadow-none",
                )}
              >
                <Icon className="mt-0.5 size-5 shrink-0 text-forest-700" aria-hidden="true" />
                <span className="min-w-0">
                  <span className="block text-[15px] font-semibold text-forest-900">{label}</span>
                  <span id={`upgrade-${kind}-hint`} className="block text-small text-ink-2">
                    {off ?? hint}
                  </span>
                </span>
              </button>
            </li>
          );
        })}
      </ul>

      {/* FinalMasterCV: "Improve with Luna" on a dotted band. */}
      <div className="mt-4 border-2 border-edge bg-mint-100 bg-dots-soft p-3">
        <button
          type="button"
          disabled={!improvable}
          onClick={onImprove}
          aria-describedby="improve-hint"
          className={cn(
            "flex min-h-11 w-full items-start gap-3 border-2 border-edge bg-surface px-4 py-3 text-left shadow-hard-sm-accent sm:w-auto sm:min-w-[24rem]",
            "hover:bg-mint-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-forest-700",
            "disabled:cursor-not-allowed disabled:border-ink-2 disabled:bg-line disabled:shadow-none",
          )}
        >
          <Sparkles className="mt-0.5 size-5 shrink-0 text-forest-700" aria-hidden="true" />
          <span className="min-w-0">
            <span className="block text-[15px] font-semibold text-forest-900">Improve with Luna</span>
            <span id="improve-hint" className="block text-small text-ink-2">
              {improvable ? "Shorter, stronger lines with the keywords your jobs ask for" : "Add a summary or a line first"}
            </span>
          </span>
        </button>
      </div>

      {changes.length ? (
        <div className="mt-5 border-t border-line pt-4">
          <h3 className="text-[15px] font-semibold">Ready to save</h3>
          <ul className="mt-1 divide-y divide-line" aria-label="Staged changes">
            {changes.map((c, i) => (
              <li key={changeKey(c, i)} className="flex items-center justify-between gap-3 py-1">
                <span className="min-w-0 text-[15px] [overflow-wrap:anywhere]">{stagedSummary(c)}</span>
                <IconButton label={`Remove: ${stagedSummary(c)}`} onClick={() => onRemove(i)} />
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="mt-5 flex flex-col-reverse gap-2 border-t border-line pt-4 sm:flex-row sm:flex-wrap sm:items-center sm:justify-end">
        <p className="text-small text-ink-2 sm:mr-auto" aria-live="polite">
          {status}
        </p>
        <Button variant="secondary" onClick={onPreview}>
          <Eye className="size-4" aria-hidden="true" />
          Preview CV
        </Button>
        <Button onClick={onUpdate} busy={saving} disabled={!dirty || saving}>
          Update CV
        </Button>
      </div>
    </section>
  );
}

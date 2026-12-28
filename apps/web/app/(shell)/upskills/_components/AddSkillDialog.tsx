"use client";

import { Button } from "@/lib/ui/Button";
import { Dialog } from "@/lib/ui/Dialog";

/** The first add asks first, because a CV change re-scores the shortlist (`useAddSkill`). Shared by the
 *  quick wins and the right column's Learn next and Your easiest win (Phase 3). */
export function AddSkillDialog({ asking, note, onCancel, onConfirm }: { asking?: string[]; note?: string; onCancel: () => void; onConfirm: () => void }) {
  const many = !!asking && asking.length > 1;
  return (
    <Dialog
      open={!!asking}
      onClose={onCancel}
      size="sm"
      title={asking?.length === 1 ? `Add ${asking[0]} to your skills?` : `Add ${asking?.length ?? 0} quick wins to your skills?`}
      description={note}
      footer={
        <>
          <Button variant="secondary" onClick={onCancel}>
            Cancel
          </Button>
          <Button onClick={onConfirm}>Add {many ? "them" : "it"}</Button>
        </>
      }
    >
      <p className="text-[15px]">
        {many ? `${asking!.join(", ")} go on the end of your skills list.` : "It goes on the end of your skills list."} Nothing else on your CV changes, and you can
        remove {many ? "them" : "it"} on the CV screen.
      </p>
    </Dialog>
  );
}

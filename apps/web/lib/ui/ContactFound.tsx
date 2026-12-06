"use client";

import { foundLine } from "@/lib/contactFound";
import type { ContactProposal } from "@/lib/types";
import { Checkbox } from "./Field";

/** 6 Dec: "Contact found: email · phone · place", and whether to keep them. Ticked by default: they
 *  are the person's own, read off the CV they just chose. Nothing when the CV gave none. */
export function ContactFound({ found, use, onUse }: { found?: ContactProposal | null; use: boolean; onUse: (use: boolean) => void }) {
  const line = foundLine(found);
  if (!line) return null;
  return (
    <div className="flex flex-col gap-1">
      <p className="text-[14px] [overflow-wrap:anywhere]">
        <span className="font-semibold">Contact found:</span> {line}
      </p>
      <Checkbox
        checked={use}
        onChange={(e) => onUse(e.target.checked)}
        label="Use these contact details"
        description="Saved with the CV, privately: contact details are added to a document only when it is exported."
      />
    </div>
  );
}

"use client";

import { cn } from "@/lib/ui/cn";

/** 3 Dec: the header's "AI summary" switch. A real switch (role, state, its own label), drawn as
 *  a sharp track to match the app's square corners. */
export function SummarySwitch({ on, onChange, disabled }: { on: boolean; onChange: (on: boolean) => void; disabled?: boolean }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label="AI summary"
      disabled={disabled}
      onClick={() => onChange(!on)}
      className="inline-flex items-center gap-2 text-small font-semibold text-ink disabled:cursor-not-allowed disabled:text-ink-2 pointer-coarse:min-h-10"
    >
      <span
        aria-hidden="true"
        className={cn("relative inline-flex h-5 w-9 shrink-0 items-center border transition-colors duration-150", on ? "border-accent bg-accent" : "border-line bg-mint-200")}
      >
        <span className={cn("absolute size-3.5 bg-surface shadow-sm transition-transform duration-150", on ? "translate-x-[18px]" : "translate-x-0.5")} />
      </span>
      AI summary
    </button>
  );
}

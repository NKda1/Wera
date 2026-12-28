import type { ReactNode } from "react";
import { cn } from "./cn";

export type Tone = "green" | "amber" | "red" | "neutral";

const tones: Record<Tone, { pill: string; dot: string }> = {
  // 19 Dec (launch look): every pill has a 2px outline; amber's is amber, so "look at this" reads twice.
  green: { pill: "border-2 border-edge bg-mint-100 text-forest-900", dot: "bg-accent" },
  amber: { pill: "border-2 border-edge-amber bg-amber-50 text-amber-700", dot: "bg-amber-500" },
  red: { pill: "border-2 border-red-700 bg-red-50 text-red-700", dot: "bg-red-700" },
  neutral: { pill: "border-2 border-edge bg-surface text-ink-2", dot: "bg-ink-2" },
};

/** Status pill: "Ready for you to review", "Needs key", "Run failed". */
export function Pill({ tone = "green", dot = true, className, children }: { tone?: Tone; dot?: boolean; className?: string; children: ReactNode }) {
  return (
    <span className={cn("inline-flex items-center gap-1.5 rounded-none px-2.5 py-0.5 text-small font-semibold", tones[tone].pill, className)}>
      {dot ? <span className={cn("size-1.5 rounded-dot", tones[tone].dot)} aria-hidden="true" /> : null}
      {children}
    </span>
  );
}

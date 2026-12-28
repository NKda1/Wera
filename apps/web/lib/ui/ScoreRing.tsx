import { scoreBand } from "../scoring";
import { cn } from "./cn";

// The band still colours the outline: forest for strong, leaf for good, pale leaf for weaker, amber
// when you need to look.
const ring = {
  strong: "border-forest-700",
  good: "border-leaf-500",
  weak: "border-leaf-500/45",
  attention: "border-amber-500",
} as const;

type Size = "sm" | "md" | "lg";

const sizes: Record<Size, string> = { sm: "size-[52px]", md: "size-16", lg: "size-[84px]" };
const text: Record<Size, string> = { sm: "text-[17px]", md: "text-[22px]", lg: "text-[30px]" };

/** 19 Dec (launch look): 52px in lists, 64px by default, 84px in a detail pane. */
export function scoreBoxSize(size: Size): string {
  return sizes[size];
}

/** Fit score in an outlined square on a small green hard shadow (the "score box"). */
export function ScoreRing({ score, roughOnly, size = "md", label }: { score: number; roughOnly?: boolean; size?: Size; label?: string }) {
  const band = scoreBand(score, roughOnly);
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center justify-center rounded-none border-2 bg-surface font-mono font-bold tabular-nums text-ink shadow-hard-sm-accent",
        sizes[size],
        text[size],
        ring[band],
      )}
      role="img"
      aria-label={label ?? `Fit ${score.toFixed(1)} out of 10${roughOnly ? ", rough title match" : ""}`}
    >
      {score.toFixed(1)}
    </span>
  );
}

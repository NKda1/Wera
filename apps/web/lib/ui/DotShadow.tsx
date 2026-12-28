import type { ReactNode } from "react";
import { cn } from "./cn";

type Tone = "dots" | "soft" | "amber" | "dark";

// An outlined block of dots on a tint, as the canvas draws it, so the shadow reads as a block and not a
// dotted strip. `dark` is for dark grounds (the landing hero): no outline, the dots alone.
const field: Record<Tone, string> = {
  dots: "border-2 border-edge bg-mint-200 bg-dots",
  soft: "border-2 border-edge bg-mint-100 bg-dots-soft",
  amber: "border-2 border-edge-amber bg-amber-50 bg-dots-amber",
  dark: "bg-dots-dark",
};

const shift = { 12: "translate-x-3 translate-y-3", 14: "translate-x-3.5 translate-y-3.5", 16: "translate-x-4 translate-y-4" } as const;

// The dotted shadow (19 Dec launch look): a dot field offset down and right behind a card. A sibling
// block rather than a pseudo-element, so screens don't repeat the markup and the card on top keeps its
// own outline and hard shadow. Decoration only, so the dots are hidden from assistive tech.
export function DotShadow({
  children,
  tone = "dots",
  offset = 14,
  className,
}: {
  children: ReactNode;
  tone?: Tone;
  offset?: keyof typeof shift;
  className?: string;
}) {
  return (
    <div className={cn("relative", className)}>
      <div aria-hidden="true" className={cn("pointer-events-none absolute inset-0", field[tone], shift[offset])} />
      <div className="relative">{children}</div>
    </div>
  );
}

import type { ComponentProps } from "react";
import { cn } from "./cn";

export type CardTone = "default" | "accent" | "amber" | "focus";

// The launch look (19 Dec): a 2px ink outline on a hard shadow. `accent` for what is selected,
// `amber` for what needs a look, `focus` for the one card a screen is about.
// 20 Dec: each tone owns its fill too, so an amber card is amber (a second bg- class lost to the first).
const tones: Record<CardTone, string> = {
  default: "bg-surface shadow-hard-lg",
  accent: "bg-surface shadow-hard-lg-accent",
  amber: "bg-amber-50 shadow-hard-lg-amber",
  focus: "bg-surface shadow-hard-xl",
};

export function cardClass(tone: CardTone = "default", className?: string) {
  return cn("rounded-card border-2 border-edge", tones[tone], className);
}

export function Card({ className, tone, ...props }: ComponentProps<"section"> & { tone?: CardTone }) {
  return <section className={cardClass(tone, className)} {...props} />;
}

export function CardHeader({ title, description, action, id }: { title: string; description?: React.ReactNode; action?: React.ReactNode; id?: string }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        <h2 id={id} className="text-[18px] font-bold tracking-[-0.01em]">
          {title}
        </h2>
        {description ? <p className="mt-0.5 text-small text-ink-2">{description}</p> : null}
      </div>
      {action}
    </div>
  );
}

export function SectionLabel({ children, className }: { children: React.ReactNode; className?: string }) {
  return <p className={cn("text-small text-ink-2", className)}>{children}</p>;
}

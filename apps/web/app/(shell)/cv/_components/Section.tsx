import { ChevronDown } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/ui/cn";
import type { SectionId } from "../_lib/editor";

/** One collapsible part of the Master CV (CV-12, 23 Nov): a heading that opens and closes it, a
 *  one-line digest while it is closed, and a mark when it has unsaved changes. The WAI accordion
 *  pattern: the button sits in the heading and names the panel it controls. */
export function Section({
  id,
  title,
  digest,
  description,
  open,
  dirty,
  onToggle,
  action,
  children,
}: {
  id: SectionId;
  title: string;
  digest: string;
  description?: ReactNode;
  open: boolean;
  dirty: boolean;
  onToggle: () => void;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section id={`sec-${id}`} aria-labelledby={`${id}-title`} className="scroll-mt-32 border-2 border-edge bg-surface shadow-hard-lg lg:scroll-mt-6">
      <div className="flex flex-wrap items-start gap-x-3 gap-y-1 px-5 pt-4 pb-4 sm:px-6">
        <h2 id={`${id}-title`} className="min-w-0 flex-1 text-[18px] font-bold tracking-[-0.01em]">
          <button
            type="button"
            aria-expanded={open}
            aria-controls={`${id}-body`}
            aria-describedby={`${id}-digest`}
            onClick={onToggle}
            className="flex min-h-11 w-full items-center gap-2 text-left hover:text-forest-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-forest-700"
          >
            <ChevronDown className={cn("size-5 shrink-0 text-ink-2 transition-transform duration-150", !open && "-rotate-90")} aria-hidden="true" />
            <span>{title}</span>
            {dirty ? (
              <span className="inline-flex items-center gap-1.5 text-small font-semibold text-amber-700">
                <span className="size-1.5 rounded-dot bg-amber-500" aria-hidden="true" />
                Unsaved
              </span>
            ) : null}
          </button>
        </h2>
        {action}
        {/* Open, the digest is hidden for sight and kept for screen readers. `sr-only` is 1px wide,
            so `w-full` must not apply then: it overrode the 1px width and pushed the page sideways. */}
        <p id={`${id}-digest`} className={cn(open ? "sr-only" : "w-full pl-7 text-small text-ink-2 [overflow-wrap:anywhere]")}>
          {digest}
        </p>
      </div>
      <div id={`${id}-body`} hidden={!open} className="border-t border-line px-5 pt-4 pb-5 sm:px-6">
        {description ? <p className="mb-4 text-small text-ink-2">{description}</p> : null}
        {children}
      </div>
    </section>
  );
}

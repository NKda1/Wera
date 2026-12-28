import type { ReactNode } from "react";
import { cn } from "./cn";

type Variant = "mint" | "outline" | "missing" | "source";

const variants: Record<Variant, string> = {
  // 19 Dec (launch look): 2px outlines. The fills keep their meaning: mint is "on your CV", amber "missing".
  mint: "rounded-none border-2 border-edge bg-mint-100 px-2.5 py-0.5 text-small text-ink",
  outline: "rounded-none border-2 border-edge bg-surface px-2.5 py-0.5 text-small text-ink-2",
  missing: "rounded-none border-2 border-edge-amber bg-amber-50 px-2.5 py-0.5 text-small text-amber-700",
  source: "rounded-none bg-mint-100 px-1.5 py-0.5 font-mono text-tag font-semibold text-forest-900",
};

export function Chip({ variant = "mint", className, title, children }: { variant?: Variant; className?: string; title?: string; children: ReactNode }) {
  return (
    <span title={title} className={cn("inline-flex max-w-full items-center gap-1 [overflow-wrap:anywhere]", variants[variant], className)}>
      {children}
    </span>
  );
}

export function ChipList({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("flex flex-wrap gap-1.5", className)}>{children}</div>;
}

/** A chip that toggles: a filter, or one reason of several. */
export function FilterChip({ active, onClick, children }: { active: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={cn(
        "inline-flex min-h-9 shrink-0 items-center gap-1.5 border-2 border-edge px-3 text-[13px] font-semibold transition-colors duration-150 pointer-coarse:min-h-11",
        active ? "bg-accent text-white shadow-hard-sm" : "bg-surface text-ink hover:text-forest-700",
      )}
    >
      {children}
    </button>
  );
}

/** A checkbox or radio drawn as a chip (19 Dec, launch look): outlined, filled green when chosen. The
 *  input stays real (sr-only), so the keyboard, forms and screen readers treat it as one. */
export function ChoiceChip({
  type = "checkbox",
  name,
  checked,
  onChange,
  children,
}: {
  type?: "checkbox" | "radio";
  name?: string;
  checked: boolean;
  onChange: () => void;
  children: ReactNode;
}) {
  return (
    <label className="flex min-h-11 cursor-pointer items-center border-2 border-edge bg-surface px-3.5 text-[14px] font-semibold has-[:checked]:bg-accent has-[:checked]:text-white has-[:checked]:shadow-hard-sm has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-forest-700">
      <input type={type} name={name} checked={checked} onChange={onChange} className="sr-only" />
      {children}
    </label>
  );
}

import { cn } from "./cn";

/** Sort as a switch, not a dropdown: the choices are faster to see than to open (the Jobs screen's
 *  switch, shared with Review on 4 Dec, M14). It wraps onto a second row rather than scroll on a
 *  phone, so every choice stays on the page. */
export function SortSwitch<K extends string>({
  value,
  options,
  onChange,
  label = "Sort",
  className,
}: {
  value: K;
  options: readonly { id: K; label: string }[];
  onChange: (v: K) => void;
  label?: string;
  className?: string;
}) {
  return (
    <div role="radiogroup" aria-label={label} className={cn("inline-flex max-w-full shrink-0 flex-wrap self-start border-2 border-edge", className)}>
      {options.map((s) => (
        <button
          key={s.id}
          type="button"
          role="radio"
          aria-checked={value === s.id}
          onClick={() => onChange(s.id)}
          className={cn(
            // 10 px a side on a phone; 14 once there is room.
            "min-h-9 px-2.5 text-[13px] font-semibold whitespace-nowrap transition-colors duration-150 sm:px-3.5 pointer-coarse:min-h-11",
            // 19 Dec (launch look): the chosen one filled green, as a selected chip is.
            value === s.id ? "bg-accent text-white shadow-hard-sm" : "text-ink-2 hover:bg-mint-50 hover:text-ink",
          )}
        >
          {s.label}
        </button>
      ))}
    </div>
  );
}

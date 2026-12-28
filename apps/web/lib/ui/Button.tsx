import Link from "next/link";
import type { ComponentProps, ReactNode } from "react";
import { cn } from "./cn";

type Variant = "primary" | "secondary" | "ghost" | "dark" | "danger";

// The launch look (19 Dec): a 2px ink outline on a hard offset shadow. Hover lifts it a pixel and
// grows the shadow; a press moves it into the shadow ("presses in"). Only transform and box-shadow
// move, and not at all for people who ask for less motion. Ghost stays flat: no outline, no shadow.
const base =
  "inline-flex min-h-11 items-center justify-center gap-2 rounded-control px-5 text-[15px] font-semibold whitespace-nowrap " +
  "transition-[translate,box-shadow] duration-150 ease-out motion-reduce:transition-none motion-reduce:translate-none motion-reduce:hover:translate-none motion-reduce:active:translate-none " +
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-forest-700 " +
  "disabled:cursor-not-allowed disabled:shadow-none disabled:translate-x-0 disabled:translate-y-0 " +
  // 19 Dec (beta): unavailable is flat grey at full strength, not a 55% fade that reads as broken. A busy
  // button is also disabled (below) but keeps its colour: it is working, not unavailable.
  "idle-disabled:border-ink-2 idle-disabled:bg-line idle-disabled:text-ink-2";

// Outlined variants share the press: lift on hover, into the shadow on press.
const pressable =
  "border-2 border-edge shadow-hard hover:-translate-x-px hover:-translate-y-px hover:shadow-[5px_5px_0_var(--c-edge)] " +
  "active:translate-x-1 active:translate-y-1 active:shadow-none";

const variants: Record<Variant, string> = {
  primary: `${pressable} bg-accent text-white hover:bg-accent-hover active:bg-accent-strong`,
  secondary: `${pressable} bg-surface text-forest-900`,
  ghost: "text-ink-2 hover:bg-mint-100 hover:text-ink",
  dark: `${pressable} bg-accent-strong text-white hover:bg-accent-hover`,
  danger: `${pressable} bg-surface text-red-700 hover:bg-red-50`,
};

export function buttonClass(variant: Variant = "primary", className?: string) {
  return cn(base, variants[variant], className);
}

export function Button({
  variant = "primary",
  className,
  busy,
  children,
  ...props
}: ComponentProps<"button"> & { variant?: Variant; busy?: boolean }) {
  return (
    // 7 Dec (M27): busy also means disabled. A busy button still took clicks, and a slow profile
    // save clicked again queued three more saves behind the first one's lock.
    <button type="button" className={buttonClass(variant, className)} aria-busy={busy || undefined} {...props} disabled={props.disabled || busy}>
      {busy ? <Spinner /> : null}
      {children}
    </button>
  );
}

export function ButtonLink({
  variant = "primary",
  className,
  children,
  ...props
}: ComponentProps<typeof Link> & { variant?: Variant; children: ReactNode }) {
  return (
    <Link className={buttonClass(variant, className)} {...props}>
      {children}
    </Link>
  );
}

export function Spinner({ className }: { className?: string }) {
  return (
    <svg className={cn("size-4 animate-spin", className)} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity="0.25" strokeWidth="3" />
      <path d="M21 12a9 9 0 0 0-9-9" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
}

"use client";

import { ArrowDownToLine, ArrowUpToLine } from "lucide-react";
import { useEffect, useRef, useState, type RefObject } from "react";
import { cn } from "@/lib/ui/cn";
import { IDLE_MS, jumpKey, jumpState, type Jump } from "./jump";

/** UX-03 (23 Nov): "Top" and "Bottom" for a long shortlist, and the Home and End keys.
 *
 *  Bottom-right, above where a toast lands and clear of the Next dev indicator in the corner;
 *  the run panel is in the page's flow at the top, so nothing floats over it. On a phone there is
 *  no gutter, so the control shows only while the page scrolls (and two seconds after) or while
 *  it has focus, and never sits over a card at rest. The jump itself is the screen's (`onJump`):
 *  "Bottom" first renders every lazily-held card. */
export function ScrollJump({ total, rendered, endRef, onJump }: { total: number; rendered: number; endRef: RefObject<HTMLElement | null>; onJump: (j: Jump) => void }) {
  const [where, setWhere] = useState({ scrollY: 0, viewport: 800, pageHeight: 0, width: 1280, endTop: null as number | null });
  const [scrolling, setScrolling] = useState(false);
  const [focused, setFocused] = useState(false);
  const jump = useRef(onJump);
  useEffect(() => {
    jump.current = onJump;
  });

  useEffect(() => {
    let frame = 0;
    let idle: ReturnType<typeof setTimeout> | undefined;
    const measure = () => {
      const end = endRef.current?.getBoundingClientRect().top;
      setWhere({
        scrollY: window.scrollY,
        viewport: window.innerHeight,
        pageHeight: document.documentElement.scrollHeight,
        width: window.innerWidth,
        endTop: end ?? null,
      });
    };
    const later = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(measure);
    };
    const onScroll = () => {
      setScrolling(true);
      clearTimeout(idle);
      idle = setTimeout(() => setScrolling(false), IDLE_MS);
      later();
    };
    measure();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", later);
    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(idle);
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", later);
    };
  }, [endRef, total, rendered]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // A KeyboardEvent's fields are getters on its prototype, so they're named, not spread.
      const { key, altKey, ctrlKey, metaKey, shiftKey, defaultPrevented } = e;
      const j = jumpKey({ key, altKey, ctrlKey, metaKey, shiftKey, defaultPrevented, target: e.target as HTMLElement | null });
      if (!j) return;
      e.preventDefault();
      jump.current(j);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  if (!total) return null;
  const s = jumpState({ total, rendered, ...where, scrolling, focused });
  const button =
    "flex w-12 flex-col items-center justify-center gap-0.5 py-2 text-tag font-semibold text-forest-900 transition-colors duration-150 hover:bg-mint-100 " +
    "focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-forest-700 disabled:cursor-default disabled:text-ink-2 disabled:opacity-50 disabled:hover:bg-transparent";

  return (
    <nav
      aria-label="Jump through the shortlist"
      onFocus={() => setFocused(true)}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setFocused(false);
      }}
      className={cn(
        "fixed right-2 bottom-[calc(5.5rem+env(safe-area-inset-bottom))] z-30 flex flex-col divide-y divide-line border border-line bg-surface shadow-lift transition-[opacity,visibility] duration-200 sm:right-4",
        // `invisible` as well as transparent: out of the tab order and the accessibility tree
        // while it isn't wanted; the keys still work.
        s.visible ? "visible opacity-100" : "invisible opacity-0",
      )}
    >
      <button type="button" className={button} onClick={() => onJump("top")} disabled={!s.top} aria-keyshortcuts="Home">
        <ArrowUpToLine className="size-4" aria-hidden="true" />
        Top
      </button>
      <button type="button" className={button} onClick={() => onJump("bottom")} disabled={!s.bottom} aria-keyshortcuts="End">
        <ArrowDownToLine className="size-4" aria-hidden="true" />
        Bottom
      </button>
    </nav>
  );
}

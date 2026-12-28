"use client";

import { useEffect, useRef } from "react";
import { cn } from "./cn";
import { revealInline, useScrollEdges } from "./scrollEdges";

export function Tabs<T extends string>({
  tabs,
  value,
  onChange,
  label,
  idPrefix,
}: {
  tabs: { id: T; label: string }[];
  value: T;
  onChange: (id: T) => void;
  label: string;
  idPrefix: string;
}) {
  const list = useRef<HTMLDivElement>(null);
  const fade = useScrollEdges(list, tabs.map((t) => t.label).join("|"));
  // On a phone the third tab can sit past the edge; a chosen tab is always brought into view.
  useEffect(() => {
    revealInline(list.current, list.current?.querySelector<HTMLElement>(`#${idPrefix}-tab-${value}`) ?? null);
  }, [value, idPrefix]);
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    const i = tabs.findIndex((t) => t.id === value);
    const next = tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
    onChange(next.id);
    list.current?.querySelector<HTMLElement>(`#${idPrefix}-tab-${next.id}`)?.focus();
  };
  return (
    <div ref={list} role="tablist" aria-label={label} onKeyDown={onKey} style={fade} className="scrollbar-none flex gap-1 overflow-x-auto border-b-2 border-edge">
      {tabs.map((t) => {
        const active = t.id === value;
        return (
          <button
            key={t.id}
            id={`${idPrefix}-tab-${t.id}`}
            role="tab"
            type="button"
            aria-selected={active}
            aria-controls={`${idPrefix}-panel-${t.id}`}
            tabIndex={active ? 0 : -1}
            onClick={() => onChange(t.id)}
            className={cn(
              // 19 Dec (launch look): the active tab is outlined on three sides and covers the rule below it.
              "-mb-0.5 min-h-11 border-2 border-b-0 px-3.5 pb-2.5 pt-2 text-[15px] whitespace-nowrap transition-colors",
              active ? "border-edge bg-surface font-semibold text-forest-900" : "border-transparent text-ink-2 hover:text-ink",
            )}
          >
            {t.label}
          </button>
        );
      })}
    </div>
  );
}

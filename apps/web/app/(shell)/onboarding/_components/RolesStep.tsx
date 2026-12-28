"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { api } from "@/lib/api";
import type { StudyField } from "@/lib/studyFields";
import type { FamilySuggestion, PersonaOptions, RoleFamily } from "@/lib/types";
import { Button } from "@/lib/ui/Button";
import { cn } from "@/lib/ui/cn";
import { DotShadow } from "@/lib/ui/DotShadow";
import { Skeleton } from "@/lib/ui/Skeleton";

import { initialTicks } from "../_lib/roles";
import { toggle } from "../_lib/persona";

const FIT: Record<FamilySuggestion["fit"], string> = { strong: "Strong fit", good: "Good fit", stretch: "Stretch" };

// "Roles you fit" (19 Dec, FinalOnboarding): the role families the saved CV points to, each with the CV
// lines behind it, read by the agent without a model call (`GET /persona/suggestions`). The person ticks;
// nothing is saved until they continue. Every other family is listed too, unticked, so none is out of
// reach now that the QA no longer asks for them. If the suggestions can't load, the families are all
// there to tick by hand.
export function RolesStep({
  options,
  field,
  saved,
  cvRoles,
  onContinue,
  busy,
}: {
  options: PersonaOptions;
  field: StudyField | undefined;
  saved: RoleFamily[];
  cvRoles: number | undefined;
  onContinue: (families: RoleFamily[]) => void;
  busy: boolean;
}) {
  const [suggestions, setSuggestions] = useState<FamilySuggestion[]>();
  const [failed, setFailed] = useState(false);
  const [ticked, setTicked] = useState<RoleFamily[]>(saved);

  useEffect(() => {
    let live = true;
    api
      .personaSuggestions()
      .then((s) => {
        if (!live) return;
        setSuggestions(s);
        setTicked(initialTicks(s, field, saved));
      })
      .catch(() => {
        if (!live) return;
        setFailed(true);
        setSuggestions([]);
        setTicked(initialTicks([], field, saved));
      });
    return () => {
      live = false;
    };
    // Once, when the step opens: the CV doesn't change while it is open.
  }, []);

  const suggested = new Set((suggestions ?? []).map((s) => s.family));
  const others = options.families.filter((f) => f.key !== "other" && !suggested.has(f.key));
  const lines = (suggestions ?? []).reduce((n, s) => n + s.evidence.length, 0);

  return (
    <section className="flex flex-col gap-6 pb-24" aria-labelledby="roles-title">
      <div className="flex flex-col gap-2">
        <h1 id="roles-title" className="text-[28px] font-bold tracking-[-0.02em]">
          The roles your CV fits
        </h1>
        <p className="text-[15px] text-ink-2">Tick every kind of role you&rsquo;d go for. WERA searches these first; you can change them later in Settings.</p>
      </div>

      {suggestions === undefined ? (
        <Skeleton className="h-40" />
      ) : (
        <>
          <DotShadow tone="soft" offset={12}>
            <div className="border-2 border-edge bg-surface p-4 text-[15px]">
              <p className="font-semibold">What WERA read</p>
              <p className="mt-1 text-ink-2">
                {failed
                  ? "WERA couldn't suggest families just now. Tick the ones you want below."
                  : suggestions.length
                    ? `${cvRoles === undefined ? "" : `${cvRoles} role${cvRoles === 1 ? "" : "s"} on your CV · `}${lines} line${lines === 1 ? "" : "s"} point to ${suggestions.length} role famil${suggestions.length === 1 ? "y" : "ies"}.`
                    : "Nothing on your CV names a role family WERA knows yet. Tick the ones you want below."}
              </p>
            </div>
          </DotShadow>

          {suggestions.length ? (
            <ul className="flex flex-col gap-4">
              {suggestions.map((s) => {
                const on = ticked.includes(s.family);
                const stretch = s.fit === "stretch";
                return (
                  <li key={s.family} className={cn("border-2 bg-surface p-4", stretch ? "border-edge-amber shadow-hard-amber" : on ? "border-edge shadow-hard-accent" : "border-edge shadow-hard")}>
                    <label className="flex cursor-pointer items-start gap-3">
                      <input type="checkbox" checked={on} onChange={() => setTicked(toggle(ticked, s.family))} className="mt-1 size-5 accent-[var(--c-accent)]" />
                      <span className="min-w-0 flex-1">
                        <span className="flex flex-wrap items-center gap-2">
                          <span className="text-[17px] font-bold">{s.label}</span>
                          <span className={cn("border-2 px-2 py-0.5 text-[12px] font-semibold", stretch ? "border-edge-amber bg-amber-50 text-amber-700" : "border-edge bg-mint-100 text-forest-900")}>
                            {FIT[s.fit]}
                          </span>
                        </span>
                        <span className="sr-only">From your CV: </span>
                        <span className="mt-2 flex flex-wrap gap-1.5">
                          {s.evidence.map((line, i) => (
                            <span key={`${line}-${i}`} className="border-2 border-edge bg-mint-50 px-2 py-0.5 text-small">
                              {line}
                            </span>
                          ))}
                        </span>
                      </span>
                    </label>
                    {stretch ? (
                      <p className="mt-2 pl-8 text-small text-amber-700">
                        One line backs this so far.{" "}
                        {/* A new tab: onboarding keeps its place only in this page. */}
                        <Link href="/upskills" target="_blank" rel="noopener" className="font-semibold underline underline-offset-2">
                          See what to learn on Upskills (opens in a new tab)
                        </Link>
                      </p>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          ) : null}

          <fieldset className="border-2 border-edge bg-surface p-4">
            <legend className="px-1 text-[14px] font-semibold">Other role families</legend>
            <div className="grid gap-x-4 sm:grid-cols-2">
              {others.map((f) => (
                <label key={f.key} className="flex min-h-11 cursor-pointer items-center gap-3 text-[15px]">
                  <input type="checkbox" checked={ticked.includes(f.key)} onChange={() => setTicked(toggle(ticked, f.key))} className="size-5 accent-[var(--c-accent)]" />
                  {f.label}
                </label>
              ))}
            </div>
          </fieldset>
        </>
      )}

      {/* 20 Dec: clear of the iPhone's home indicator. */}
      <div className="sticky bottom-0 -mx-4 flex flex-wrap items-center justify-between gap-3 border-t-2 border-edge bg-surface px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
        <p className="text-[15px] font-semibold" aria-live="polite">
          {ticked.length} role famil{ticked.length === 1 ? "y" : "ies"} selected
        </p>
        <Button onClick={() => onContinue(ticked)} busy={busy} disabled={suggestions === undefined}>
          Continue
        </Button>
      </div>
    </section>
  );
}

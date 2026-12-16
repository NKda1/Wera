"use client";

import { useEffect, useState } from "react";

import type { PlanUsage } from "@/lib/types";
import { Card, CardHeader } from "@/lib/ui/Card";

const PLAN_LABEL: Record<PlanUsage["plan"], string> = { beta: "Beta", standard: "Standard", pro: "Pro" };

/** One row: what the plan allows, and what has been used of it. "No limit" when the plan sets none. */
export function usageRows(u: PlanUsage): { label: string; used: string; of: string }[] {
  const of = (n: number | undefined | null) => (n == null ? "no limit" : n.toLocaleString("en-GB"));
  return [
    { label: "Searches in 24 hours", used: String(u.searchesToday), of: of(u.searchesPerDay) },
    { label: "Jobs scored in 24 hours", used: String(u.scoresToday), of: of(u.scoresPerDay) },
    {
      label: "Google searches this month",
      used: u.serperThisMonth == null ? "–" : u.serperThisMonth.toLocaleString("en-GB"),
      of: of(u.serperPerMonth),
    },
    { label: "Model budget this week", used: `$${u.spentThisWeekUsd.toFixed(2)}`, of: `$${u.weeklyBudgetUsd.toFixed(2)}` },
    { label: "Page-reading credits this week", used: u.firecrawlThisWeek.toLocaleString("en-GB"), of: of(u.firecrawlPerWeek) },
  ];
}

/** 15 Dec (M47): "Your plan", hosted only, read-only during the beta: the account's plan and what it has used
 *  of each limit (`GET /account/plan`). Plans are changed by an admin for now; Stripe comes next. */
export function PlanCard() {
  const [usage, setUsage] = useState<PlanUsage | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let live = true;
    fetch("/api/account/plan")
      .then((res) => (res.ok ? (res.json() as Promise<PlanUsage>) : Promise.reject(new Error(String(res.status)))))
      .then((data) => live && setUsage(data))
      .catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
  }, []);

  return (
    <Card className="p-5 sm:p-6" aria-labelledby="your-plan-title">
      <CardHeader
        id="your-plan-title"
        title="Your plan"
        description={usage ? `${PLAN_LABEL[usage.plan]}. Free during the beta.` : "What your plan allows, and what you've used."}
      />
      {usage ? (
        <dl className="mt-4 grid grid-cols-1 gap-x-6 gap-y-2 text-small sm:grid-cols-2">
          {usageRows(usage).map((row) => (
            <div key={row.label} className="flex items-baseline justify-between gap-3 border-b border-line pb-1.5">
              <dt className="text-ink-2">{row.label}</dt>
              <dd className="tabular-nums">
                {row.used} <span className="text-ink-2">of {row.of}</span>
              </dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className="mt-3 text-small text-ink-2">{failed ? "Couldn't load your plan just now." : "Loading…"}</p>
      )}
      {usage?.adminBudget ? <p className="mt-3 text-small text-ink-2">Your weekly budget was set for you by WERA.</p> : null}
    </Card>
  );
}

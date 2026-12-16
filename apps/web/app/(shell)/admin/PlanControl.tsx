"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import type { PlanName } from "@/lib/types";
import { Select } from "@/lib/ui/Field";

const PLANS: PlanName[] = ["beta", "standard", "pro"];

/** 15 Dec (M47): an account's plan on /admin. Changing it saves at once (audited, `plans.set_plan`); the
 *  account's limits follow the plan from its next search, score or model call. */
export function PlanControl({ account, plan }: { account: string; plan: PlanName }) {
  const router = useRouter();
  const [value, setValue] = useState<PlanName>(plan);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  const save = async (next: PlanName) => {
    const before = value;
    setValue(next);
    setBusy(true);
    setError(undefined);
    const res = await fetch(`/api/admin/accounts/${encodeURIComponent(account)}/plan`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ plan: next }),
    }).catch(() => null);
    setBusy(false);
    if (!res?.ok) {
      const data = await res?.json().catch(() => null);
      setValue(before);
      setError(data?.error?.message ?? "Couldn't change the plan.");
      return;
    }
    router.refresh();
  };

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Select
        aria-label={`Plan for ${account}`}
        className="max-w-32"
        value={value}
        disabled={busy}
        onChange={(e) => save(e.target.value as PlanName)}
      >
        {PLANS.map((p) => (
          <option key={p} value={p}>
            {p}
          </option>
        ))}
      </Select>
      {error ? <span className="text-small text-red-700">{error}</span> : null}
    </div>
  );
}

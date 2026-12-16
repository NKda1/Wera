"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button } from "@/lib/ui/Button";
import { Input } from "@/lib/ui/Field";

/** 15 Dec (M42): an account's weekly model budget on /admin. "Save" sets it for the account (hosted, a person
 *  can't raise their own past the platform's); "Reset" goes back to the platform's. Both are audited. */
export function BudgetControl({ account, budget, set }: { account: string; budget: number; set: number | null }) {
  const router = useRouter();
  const [text, setText] = useState(String(set ?? budget));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  const save = async (value: number | null) => {
    setBusy(true);
    setError(undefined);
    const res = await fetch(`/api/admin/accounts/${encodeURIComponent(account)}/budget`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ weeklyBudgetUsd: value }),
    }).catch(() => null);
    setBusy(false);
    if (!res?.ok) {
      const data = await res?.json().catch(() => null);
      setError(data?.error?.message ?? "Couldn't save the budget.");
      return;
    }
    router.refresh();
  };

  const value = Number(text);
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Input
        aria-label={`Weekly budget for ${account}`}
        inputMode="decimal"
        className="max-w-24 tabular-nums"
        value={text}
        onChange={(e) => setText(e.target.value)}
        invalid={!!error}
      />
      <Button variant="secondary" busy={busy} disabled={!Number.isFinite(value) || value < 0} onClick={() => save(value)}>
        Save
      </Button>
      {set !== null ? (
        <Button variant="ghost" busy={busy} onClick={() => save(null)}>
          Reset
        </Button>
      ) : null}
      {error ? <span className="text-small text-red-700">{error}</span> : null}
    </div>
  );
}

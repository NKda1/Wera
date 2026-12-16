"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import type { KillSwitches } from "@/lib/types";

type Switch = "crawler" | "scoring" | "harvest" | "search";

const SWITCHES: { name: Switch; label: string; stops: string }[] = [
  { name: "search", label: "Search", stops: "every new search or intake run (503 SEARCH_PAUSED)" },
  { name: "scoring", label: "Scoring", stops: "every fit score" },
  { name: "crawler", label: "Crawler", stops: "the crawler's workers claiming boards" },
  { name: "harvest", label: "Harvest", stops: "the job APIs' daily harvest" },
];

/** 15 Dec (M45): the kill switches on /admin. Each toggle saves at once (audited, `kill.set`) and is in force on
 *  every agent process within ten seconds; a provider ticked off is refused by the guard as an open breaker. */
export function KillControl({ initial }: { initial: KillSwitches }) {
  const router = useRouter();
  const [state, setState] = useState<KillSwitches>(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  const save = async (body: Partial<Record<Switch, boolean>> & { providersOff?: string[] }) => {
    setBusy(true);
    setError(undefined);
    const res = await fetch("/api/admin/kill", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }).catch(() => null);
    setBusy(false);
    const data = await res?.json().catch(() => null);
    if (!res?.ok) {
      setError(data?.error?.message ?? "Couldn't save the switch.");
      return;
    }
    setState(data as KillSwitches);
    router.refresh();
  };

  const toggleProvider = (provider: string, off: boolean) => {
    const next = off ? [...state.providersOff, provider] : state.providersOff.filter((p) => p !== provider);
    void save({ providersOff: next });
  };

  return (
    <div className="mt-4 flex flex-col gap-4">
      <ul className="flex flex-col gap-2">
        {SWITCHES.map((s) => (
          <li key={s.name}>
            <label className="flex items-start gap-2 text-small">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={state[s.name]}
                disabled={busy}
                onChange={(e) => void save({ [s.name]: e.target.checked })}
              />
              <span>
                <span className="font-semibold">{s.label} killed</span>
                <span className="text-ink-2"> — stops {s.stops}.</span>
              </span>
            </label>
          </li>
        ))}
      </ul>
      <fieldset className="text-small">
        <legend className="font-semibold">Providers switched off</legend>
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-2">
          {state.providers.map((p) => (
            <label key={p} className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={state.providersOff.includes(p)}
                disabled={busy}
                onChange={(e) => toggleProvider(p, e.target.checked)}
              />
              {p}
            </label>
          ))}
        </div>
      </fieldset>
      {state.setAt ? (
        <p className="text-small text-ink-2">
          Last set by <span className="font-mono">{state.setBy}</span> at {state.setAt}.
        </p>
      ) : null}
      {error ? <p className="text-small text-red-700">{error}</p> : null}
    </div>
  );
}

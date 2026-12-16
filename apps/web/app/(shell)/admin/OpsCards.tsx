import { formatAgo } from "@/lib/format";
import { agent } from "@/lib/server/agent";
import type { AdminForecast, KillSwitches } from "@/lib/types";
import { Card, CardHeader } from "@/lib/ui/Card";

import { KillControl } from "./KillControl";

const th = "border-b border-line px-2 py-1.5 text-left font-semibold";
const td = "border-b border-line px-2 py-1.5 align-top";

function amount(value: number | null | undefined, unit: string): string {
  if (value === null || value === undefined) return "—";
  if (unit === "usd") return `$${value.toFixed(2)}`;
  return `${Math.round(value).toLocaleString("en-GB")}${unit === "mb" ? " MB" : ""}`;
}

const days = (n: number | null | undefined) => (n === null || n === undefined ? "—" : `${n}`);

/** 15 Dec (M45): the kill switches, the quota forecast (days left at this week's rate) and the last balance
 *  check. The page has already checked the admin (and the agent checks again); a failure shows a line. */
export async function OpsCards() {
  const [kill, forecast] = await Promise.all([
    agent.adminKill().catch((): KillSwitches | null => null),
    agent.adminForecast().catch((): AdminForecast | null => null),
  ]);
  return (
    <>
      <Card className="p-5 sm:p-6" aria-labelledby="admin-kill">
        <CardHeader
          id="admin-kill"
          title="Kill switches"
          description="Stop one kind of work at once, without editing config/wera.yaml on the host. Runbook: docs/wiki/Runbooks.md."
        />
        {kill ? <KillControl initial={kill} /> : <p className="mt-3 text-small text-ink-2">The switches couldn&apos;t be read just now.</p>}
      </Card>

      <Card className="p-5 sm:p-6" aria-labelledby="admin-forecast">
        <CardHeader
          id="admin-forecast"
          title="Forecast"
          description="Each plan's month at this week's rate. Serper and Firecrawl against guard.monthly; the models against the OpenRouter key's credit."
        />
        {forecast ? (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full min-w-[640px] text-small">
              <thead>
                <tr>
                  <th className={th}>Provider</th>
                  <th className={`${th} text-right`}>Last 7 days</th>
                  <th className={`${th} text-right`}>A day</th>
                  <th className={`${th} text-right`}>This month</th>
                  <th className={`${th} text-right`}>Left</th>
                  <th className={`${th} text-right`}>Days left</th>
                  <th className={`${th} text-right`}>Resets in</th>
                </tr>
              </thead>
              <tbody>
                {forecast.rows.map((r) => (
                  <tr key={r.provider} className={r.low ? "text-red-700" : undefined}>
                    <td className={td}>
                      {r.provider}
                      {r.low ? " (low)" : ""}
                    </td>
                    <td className={`${td} text-right tabular-nums`}>{amount(r.used7D, r.unit)}</td>
                    <td className={`${td} text-right tabular-nums`}>{amount(r.avgDaily7D, r.unit)}</td>
                    <td className={`${td} text-right tabular-nums`}>{amount(r.monthToDate, r.unit)}</td>
                    <td className={`${td} text-right tabular-nums`}>
                      {amount(r.left, r.unit)}
                      {r.plan !== null && r.plan !== undefined ? ` of ${amount(r.plan, r.unit)}` : ""}
                    </td>
                    <td className={`${td} text-right tabular-nums`}>{days(r.daysLeft)}</td>
                    <td className={`${td} text-right tabular-nums`}>{r.daysToReset}d</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="mt-3 text-small text-ink-2">The forecast couldn&apos;t be read just now.</p>
        )}
      </Card>

      <Card className="p-5 sm:p-6" aria-labelledby="admin-balances">
        <CardHeader
          id="admin-balances"
          title="Balances"
          description={
            forecast?.balances
              ? `Checked ${formatAgo(forecast.balances.checkedAt)}, every six hours. Admins are emailed below 20% or under seven days left.`
              : "Checked every six hours on hosted WERA. No check has run yet."
          }
        />
        {forecast?.balances ? (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full min-w-[560px] text-small">
              <thead>
                <tr>
                  <th className={th}>Balance</th>
                  <th className={`${th} text-right`}>Left</th>
                  <th className={`${th} text-right`}>Share left</th>
                  <th className={`${th} text-right`}>Days left</th>
                  <th className={th}>Note</th>
                </tr>
              </thead>
              <tbody>
                {forecast.balances.rows.map((b) => (
                  <tr key={b.name} className={b.low ? "text-red-700" : undefined}>
                    <td className={td}>
                      {b.name}
                      {b.low ? " (low)" : ""}
                    </td>
                    <td className={`${td} text-right tabular-nums`}>
                      {b.ok ? `${amount(b.left, b.unit)} of ${amount(b.total, b.unit)}` : "no answer"}
                    </td>
                    <td className={`${td} text-right tabular-nums`}>
                      {b.fractionLeft === null || b.fractionLeft === undefined ? "—" : `${Math.round(b.fractionLeft * 100)}%`}
                    </td>
                    <td className={`${td} text-right tabular-nums`}>{days(b.daysLeft)}</td>
                    <td className={`${td} text-ink-2`}>{b.note ?? ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </Card>
    </>
  );
}

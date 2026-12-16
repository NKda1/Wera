import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { formatAgo } from "@/lib/format";
import { currentAccount } from "@/lib/server/account";
import { agent } from "@/lib/server/agent";
import { hostedMode } from "@/lib/server/env";
import { ApiError } from "@/lib/server/http";
import type { AdminOverview } from "@/lib/types";
import { Card, CardHeader } from "@/lib/ui/Card";

import { BudgetControl } from "./BudgetControl";
import { FeedbackCard } from "./FeedbackCard";
import { OpsCards } from "./OpsCards";
import { PlanControl } from "./PlanControl";

export const metadata: Metadata = { title: "Admin" };

// 15 Dec (M42): the admin page. Plain tables: every account (role, created, last run, the week's spend and
// budget), the providers' meters and breakers (`wera providers status`), and the latest audit rows.
// Server-guarded, and a 404 to anyone else, so the page doesn't say it exists: hosted, the session must
// have a second factor (aal2) before the agent is even asked, and the agent checks the role (and aal2)
// itself. Self-hosted, the local account is the admin.
async function load(): Promise<AdminOverview> {
  if (hostedMode() && (await currentAccount())?.aal !== "aal2") notFound();
  try {
    return await agent.adminOverview();
  } catch (err) {
    if (err instanceof ApiError && (err.status === 401 || err.status === 403)) notFound();
    throw err;
  }
}

const usd = (n: number) => `$${n.toFixed(2)}`;
const th = "border-b border-line px-2 py-1.5 text-left font-semibold";
const td = "border-b border-line px-2 py-1.5 align-top";

export default async function AdminPage() {
  const data = await load();
  return (
    <div className="flex flex-col gap-5">
      <h1 className="text-[28px] font-bold tracking-[-0.02em]">Admin</h1>

      <Card className="p-5 sm:p-6" aria-labelledby="admin-accounts">
        <CardHeader id="admin-accounts" title="Accounts" description={`${data.accounts.length} shown, newest first.`} />
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[840px] text-small">
            <thead>
              <tr>
                <th className={th}>Email</th>
                <th className={th}>Role</th>
                <th className={th}>Plan</th>
                <th className={th}>Created</th>
                <th className={th}>Last run</th>
                <th className={`${th} text-right`}>Spent this week</th>
                <th className={th}>Weekly budget</th>
              </tr>
            </thead>
            <tbody>
              {data.accounts.map((a) => (
                <tr key={a.id}>
                  <td className={td}>
                    {a.email ?? <span className="text-ink-2">no email</span>}
                    <div className="font-mono text-[12px] text-ink-2">{a.id}</div>
                  </td>
                  <td className={td}>{a.role}</td>
                  <td className={td}>
                    <PlanControl account={a.id} plan={a.plan} />
                  </td>
                  <td className={td}>{formatAgo(a.createdAt)}</td>
                  <td className={td}>{a.lastRunAt ? formatAgo(a.lastRunAt) : "never"}</td>
                  <td className={`${td} text-right tabular-nums`}>{usd(a.spentThisWeekUsd)}</td>
                  <td className={td}>
                    <BudgetControl account={a.id} budget={a.weeklyBudgetUsd} set={a.adminBudgetUsd ?? null} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <Card className="p-5 sm:p-6" aria-labelledby="admin-providers">
        <CardHeader id="admin-providers" title="Providers" description="Each provider's breaker and today's use (wera providers status)." />
        {data.providers ? (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full min-w-[560px] text-small">
              <thead>
                <tr>
                  <th className={th}>Provider</th>
                  <th className={th}>Breaker</th>
                  <th className={`${th} text-right`}>Used today</th>
                  <th className={`${th} text-right`}>Shared answers</th>
                </tr>
              </thead>
              <tbody>
                {data.providers.map((p) => (
                  <tr key={p.provider}>
                    <td className={td}>{p.provider}</td>
                    <td className={td}>{p.openFor ? `open ${p.openFor}s${p.why ? ` (${p.why})` : ""}` : "closed"}</td>
                    <td className={`${td} text-right tabular-nums`}>
                      {p.usedToday}
                      {p.daily ? ` of ${p.daily}` : ""}
                    </td>
                    <td className={`${td} text-right tabular-nums`}>{p.answers}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="mt-3 text-small text-ink-2">{data.providersNote ?? "Not available."}</p>
        )}
      </Card>

      {/* 15 Dec (M46): what people sent with the Feedback button. */}
      {/* 15 Dec (M45): the kill switches, the quota forecast and the last balance check. */}
      <OpsCards />

      <FeedbackCard />

      <Card className="p-5 sm:p-6" aria-labelledby="admin-audit">
        <CardHeader id="admin-audit" title="Audit" description="Every admin action, newest first." />
        {data.audit.length ? (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full min-w-[560px] text-small">
              <thead>
                <tr>
                  <th className={th}>When</th>
                  <th className={th}>Who</th>
                  <th className={th}>Action</th>
                  <th className={th}>Target</th>
                  <th className={th}>Detail</th>
                </tr>
              </thead>
              <tbody>
                {data.audit.map((row) => (
                  <tr key={row.id}>
                    <td className={td}>{formatAgo(row.at)}</td>
                    <td className={`${td} font-mono text-[12px]`}>{row.actor}</td>
                    <td className={td}>{row.action}</td>
                    <td className={`${td} font-mono text-[12px]`}>{row.target ?? ""}</td>
                    <td className={`${td} font-mono text-[12px]`}>{JSON.stringify(row.detail)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="mt-3 text-small text-ink-2">No admin actions yet.</p>
        )}
      </Card>
    </div>
  );
}

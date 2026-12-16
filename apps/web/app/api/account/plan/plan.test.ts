import { describe, expect, it, vi } from "vitest";

import { usageRows } from "@/app/(shell)/settings/PlanCard";
import type { PlanUsage } from "@/lib/types";

// 15 Dec (M47): "Your plan" in Settings. The route hands the request to the agent's `GET /account/plan`; the
// card shows each limit with what has been used of it, and "no limit" where the plan sets none.

const agent = vi.hoisted(() => ({ forward: vi.fn() }));
vi.mock("@/lib/server/agent", () => ({ forward: agent.forward }));

import { GET } from "./route";

const usage: PlanUsage = {
  plan: "beta",
  applies: true,
  adminBudget: false,
  scoresPerDay: 100,
  scoresToday: 12,
  searchesPerDay: 6,
  searchesToday: 2,
  serperPerMonth: 1500,
  serperThisMonth: 40,
  weeklyBudgetUsd: 1.5,
  spentThisWeekUsd: 0.25,
  firecrawlPerWeek: 600,
  firecrawlThisWeek: 30,
};

describe("GET /api/account/plan", () => {
  it("asks the agent for the account's plan", async () => {
    agent.forward.mockResolvedValue(Response.json(usage));
    const req = new Request("https://wera.test/api/account/plan");
    const res = await GET(req);
    expect(agent.forward).toHaveBeenCalledWith(req, "/account/plan");
    expect((await res.json()).plan).toBe("beta");
  });
});

describe("usageRows", () => {
  it("shows each limit with what is used", () => {
    const rows = usageRows(usage);
    expect(rows.map((r) => `${r.label}: ${r.used} of ${r.of}`)).toEqual([
      "Searches in 24 hours: 2 of 6",
      "Jobs scored in 24 hours: 12 of 100",
      "Google searches this month: 40 of 1,500",
      "Model budget this week: $0.25 of $1.50",
      "Page-reading credits this week: 30 of 600",
    ]);
  });

  it("says no limit where the plan sets none, and a dash for a count it couldn't read", () => {
    const rows = usageRows({ ...usage, applies: false, searchesPerDay: undefined, serperPerMonth: undefined, serperThisMonth: undefined });
    expect(rows[0].of).toBe("no limit");
    expect(rows[2]).toEqual({ label: "Google searches this month", used: "–", of: "no limit" });
  });
});

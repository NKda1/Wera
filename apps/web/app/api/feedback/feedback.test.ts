import { beforeEach, describe, expect, it, vi } from "vitest";

// 15 Dec (M46): the Feedback button's route passes the message to the agent, which checks and stores it.

const agent = vi.hoisted(() => ({ forward: vi.fn() }));
vi.mock("@/lib/server/agent", () => ({ forward: agent.forward }));

import { POST } from "./route";
import { GET } from "../admin/feedback/route";

describe("feedback routes", () => {
  beforeEach(() => agent.forward.mockReset());

  it("POST /api/feedback goes to the agent's /feedback", async () => {
    agent.forward.mockResolvedValue(Response.json({ id: 1, at: "2026-12-15T12:00:00.000Z" }));
    const req = new Request("https://wera.test/api/feedback", {
      method: "POST",
      body: JSON.stringify({ message: "Great", rating: 5, page: "/jobs" }),
      headers: { "content-type": "application/json" },
    });
    const res = await POST(req);
    expect(agent.forward).toHaveBeenCalledWith(req, "/feedback");
    expect(res.status).toBe(200);
    expect((await res.json()).id).toBe(1);
  });

  it("passes the agent's refusal on", async () => {
    agent.forward.mockResolvedValue(Response.json({ error: { code: "VALIDATION", message: "Too long" } }, { status: 422 }));
    const res = await POST(new Request("https://wera.test/api/feedback", { method: "POST", body: "{}" }));
    expect(res.status).toBe(422);
  });

  it("GET /api/admin/feedback goes to the agent's admin route", async () => {
    agent.forward.mockResolvedValue(Response.json({ items: [] }));
    const req = new Request("https://wera.test/api/admin/feedback");
    await GET(req);
    expect(agent.forward).toHaveBeenCalledWith(req, "/admin/feedback");
  });
});

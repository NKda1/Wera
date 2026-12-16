import { beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

// 15 Dec (M43): "Delete my account". The agent is a stand-in: the route passes the confirmation on, and
// signs the person out only when the agent says the account is gone.

const agent = vi.hoisted(() => ({ forward: vi.fn() }));
vi.mock("@/lib/server/agent", () => ({ forward: agent.forward }));

import { DELETE } from "./route";

function request(confirm: string): NextRequest {
  return new NextRequest("https://wera.test/api/account", {
    method: "DELETE",
    body: JSON.stringify({ confirm }),
    headers: { "content-type": "application/json", cookie: "sb-example-auth-token=session; wera_consent=necessary" },
  });
}

describe("DELETE /api/account", () => {
  beforeEach(() => agent.forward.mockReset());

  it("passes the confirmation to the agent and signs the person out", async () => {
    agent.forward.mockResolvedValue(Response.json({ rows: { users: 1 }, redisKeys: 2, threads: 0, authUser: true }));
    const req = request("DELETE");
    const res = await DELETE(req);
    expect(agent.forward).toHaveBeenCalledWith(req, "/account");
    expect(res.status).toBe(200);
    expect((await res.json()).authUser).toBe(true);
    const cleared = res.cookies.get("sb-example-auth-token");
    expect(cleared?.value).toBe("");
    expect(cleared?.maxAge).toBe(0);
    // The cookie choice isn't a session cookie, and stays.
    expect(res.cookies.get("wera_consent")).toBeUndefined();
  });

  it("keeps the session when the agent refuses", async () => {
    agent.forward.mockResolvedValue(Response.json({ error: { code: "LOCAL_ACCOUNT", message: "no" } }, { status: 409 }));
    const res = await DELETE(request("DELETE"));
    expect(res.status).toBe(409);
    expect(res.cookies.get("sb-example-auth-token")).toBeUndefined();
    expect((await res.json()).error.code).toBe("LOCAL_ACCOUNT");
  });
});

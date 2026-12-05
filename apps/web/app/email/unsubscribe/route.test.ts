import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

// The new-jobs email's off switch (5 Dec). The agent is a stand-in: it says whether the token fits.
const agent = vi.hoisted(() => ({ turnOffDigest: vi.fn(async (_a: string, _t: string) => true) }));
vi.mock("@/lib/server/agent", () => agent);

import { POST } from "./route";

function post(query: string, fields: Record<string, string>): NextRequest {
  const body = new FormData();
  for (const [name, value] of Object.entries(fields)) body.set(name, value);
  return new NextRequest(`https://wera.test/email/unsubscribe${query}`, { method: "POST", body });
}

describe("/email/unsubscribe", () => {
  const saved = process.env.WERA_PUBLIC_URL;
  beforeEach(() => {
    process.env.WERA_PUBLIC_URL = "https://wera.test";
    agent.turnOffDigest.mockReset();
    agent.turnOffDigest.mockResolvedValue(true);
  });
  afterEach(() => {
    if (saved === undefined) delete process.env.WERA_PUBLIC_URL;
    else process.env.WERA_PUBLIC_URL = saved;
  });

  it("answers the inbox's one-click Unsubscribe with a 200 and no page", async () => {
    const response = await POST(post("?a=ana&t=tok", { "List-Unsubscribe": "One-Click" }));
    expect(agent.turnOffDigest).toHaveBeenCalledWith("ana", "tok");
    expect(response.status).toBe(200);
    expect(response.headers.get("location")).toBeNull();
  });

  it("sends the confirm page's form back to the page, done", async () => {
    const response = await POST(post("", { a: "ana", t: "tok" }));
    expect(agent.turnOffDigest).toHaveBeenCalledWith("ana", "tok");
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe("https://wera.test/email/off?done=1");
  });

  it("says the link isn't valid when the agent refuses it, or it has no token", async () => {
    agent.turnOffDigest.mockResolvedValue(false);
    expect((await POST(post("?a=ana&t=bad", { "List-Unsubscribe": "One-Click" }))).status).toBe(400);
    expect((await POST(post("", { a: "ana", t: "bad" }))).headers.get("location")).toBe("https://wera.test/email/off?error=1");
    agent.turnOffDigest.mockClear();
    expect((await POST(post("", { a: "ana" }))).headers.get("location")).toBe("https://wera.test/email/off?error=1");
    expect(agent.turnOffDigest).not.toHaveBeenCalled();
  });
});

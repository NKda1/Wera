import { describe, expect, it, vi } from "vitest";

// 3 Dec: "Re-check ATS" on the review screen. The route only forwards, to the agent's route of the
// same shape, with the id encoded as one path segment.

const forward = vi.hoisted(() => vi.fn(async (_req: Request, path: string) => Response.json({ path })));

vi.mock("@/lib/server/agent", () => ({ forward, seg: (v: string) => encodeURIComponent(v) }));

import { POST } from "./route";

describe("POST /api/applications/:id/ats/recheck", () => {
  it("forwards to the agent's recheck route for that application", async () => {
    const req = new Request("https://wera.test/api/applications/app-1/ats/recheck", { method: "POST", body: "{}" });
    const res = await POST(req, { params: Promise.resolve({ id: "app-1" }) });
    expect(await res.json()).toEqual({ path: "/applications/app-1/ats/recheck" });
    expect(forward).toHaveBeenCalledWith(req, "/applications/app-1/ats/recheck");
  });

  it("can't be steered to another agent route by the id", async () => {
    const req = new Request("https://wera.test/api/applications/x/ats/recheck", { method: "POST" });
    await POST(req, { params: Promise.resolve({ id: "../jobs/clear" }) });
    expect(forward).toHaveBeenLastCalledWith(req, "/applications/..%2Fjobs%2Fclear/ats/recheck");
  });
});

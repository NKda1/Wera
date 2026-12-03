import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { NextRequest } from "next/server";

import { proxy } from "./proxy";

// Hosted sign-in (Phase 3, M2): with no session, a page sends the person to sign in and an API call
// gets a 401. Self-hosted, the proxy does nothing. The Supabase project here is a stand-in: with no
// session cookie, `getClaims` answers without a network call.

const HOSTED = { WERA_HOSTED: "true", NEXT_PUBLIC_SUPABASE_URL: "https://example.supabase.co", NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_test" };

function request(path: string): NextRequest {
  return new NextRequest(`http://localhost:3000${path}`);
}

describe("the proxy", () => {
  const saved: Record<string, string | undefined> = {};

  beforeEach(() => {
    for (const key of [...Object.keys(HOSTED), "WERA_HOSTED"]) saved[key] = process.env[key];
  });
  afterEach(() => {
    for (const [key, value] of Object.entries(saved)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  });

  it("does nothing self-hosted", async () => {
    delete process.env.WERA_HOSTED;
    const response = await proxy(request("/jobs"));
    expect(response.status).toBe(200);
    expect(response.headers.get("location")).toBeNull();
  });

  it("sends a signed-out page request to sign in, keeping where it was going", async () => {
    Object.assign(process.env, HOSTED);
    const response = await proxy(request("/review/app-1"));
    expect(response.status).toBe(307);
    const location = new URL(response.headers.get("location") ?? "");
    expect(location.pathname).toBe("/login");
    expect(location.searchParams.get("next")).toBe("/review/app-1");
  });

  it("answers a signed-out API call with 401, not a redirect", async () => {
    Object.assign(process.env, HOSTED);
    const response = await proxy(request("/api/jobs"));
    expect(response.status).toBe(401);
    expect(await response.json()).toMatchObject({ error: { code: "SIGN_IN_REQUIRED" } });
  });

  it("leaves the sign-in page, its form routes and the emailed links open", async () => {
    Object.assign(process.env, HOSTED);
    for (const path of ["/login", "/auth/confirm", "/auth/callback", "/auth/password", "/auth/reset", "/auth/resend"]) {
      const response = await proxy(request(path));
      expect(response.headers.get("location")).toBeNull();
    }
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { proxy } from "./proxy";

// A signed-in request needs a session `getClaims` will accept, and a real one needs a signed token.
// `session.signedIn` swaps in claims for those tests (3 Dec); otherwise the real client answers.
const session = vi.hoisted(() => ({ signedIn: false }));
vi.mock("@supabase/ssr", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@supabase/ssr")>();
  return {
    ...actual,
    createServerClient: ((...args: Parameters<typeof actual.createServerClient>) => {
      const client = actual.createServerClient(...args);
      if (session.signedIn) client.auth.getClaims = (async () => ({ data: { claims: { sub: "user-1" } }, error: null })) as never;
      return client;
    }) as typeof actual.createServerClient,
  };
});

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
    session.signedIn = false;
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

  // 4 Dec (M16): a mail client loads the emails' logo with no session.
  it("serves the email images to a signed-out mail client, and nothing that only starts like /email", async () => {
    Object.assign(process.env, HOSTED);
    for (const path of ["/email/logo.png", "/email/logo@2x.png"]) {
      const response = await proxy(request(path));
      expect(response.headers.get("location")).toBeNull();
    }
    const other = await proxy(request("/emails"));
    expect(other.status).toBe(307);
  });

  it("lets a signed-out visitor see the landing page, and only that exact path", async () => {
    Object.assign(process.env, HOSTED);
    const landing = await proxy(request("/"));
    expect(landing.status).toBe(200);
    expect(landing.headers.get("location")).toBeNull();
    for (const path of ["/anything", "/jobs", "/loginx", "/auth"]) {
      const response = await proxy(request(path));
      expect(response.status).toBe(307);
      expect(new URL(response.headers.get("location") ?? "").pathname).toBe("/login");
    }
  });

  it("still sends a signed-out /jobs to sign in and answers a signed-out API call with 401", async () => {
    Object.assign(process.env, HOSTED);
    const jobs = await proxy(request("/jobs"));
    expect(jobs.status).toBe(307);
    expect(jobs.headers.get("location")).toBe("http://localhost:3000/login?next=%2Fjobs");
    const api = await proxy(request("/api/x"));
    expect(api.status).toBe(401);
    expect(await api.json()).toMatchObject({ error: { code: "SIGN_IN_REQUIRED" } });
  });

  it("tells the browser not to keep a signed-in page, so Back after signing out can't show it", async () => {
    Object.assign(process.env, HOSTED);
    session.signedIn = true;
    for (const path of ["/jobs", "/", "/review/app-1"]) {
      const response = await proxy(request(path));
      expect(response.headers.get("location")).toBeNull();
      expect(response.headers.get("cache-control")).toBe("private, no-store");
    }
  });

  it("leaves a signed-in API call's caching to its route", async () => {
    Object.assign(process.env, HOSTED);
    session.signedIn = true;
    const response = await proxy(request("/api/jobs"));
    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBeNull();
  });
});

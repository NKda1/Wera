import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import nextConfig from "./next.config";
import { proxy } from "./proxy";
import { contentSecurityPolicy, SECURITY_HEADERS } from "./lib/securityHeaders";
import { limitsFor, setLimitersForTest, type LimitKind } from "./lib/server/ratelimit";
import { verifyTurnstile } from "./lib/server/turnstile";

// 15 Dec (M42): the front door — cross-site requests refused, the request limits, the CSP with its nonce,
// the static security headers, and the Turnstile check. Redis and Cloudflare are stand-ins: no request
// leaves the test.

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

const HOSTED = { WERA_HOSTED: "true", NEXT_PUBLIC_SUPABASE_URL: "https://example.supabase.co", NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_test" };
const KEYS = [...Object.keys(HOSTED), "WERA_PUBLIC_URL", "TURNSTILE_SECRET_KEY"];

function request(path: string, init: { method?: string; headers?: Record<string, string> } = {}): NextRequest {
  return new NextRequest(`http://localhost:3000${path}`, { method: init.method ?? "GET", headers: init.headers });
}

/** A limiter that allows `allow` calls per key, then refuses with a reset 30 s away. Records each call. */
function fakeLimiters(allow: number) {
  const calls: { kind: LimitKind; key: string }[] = [];
  const counts = new Map<string, number>();
  const make = (kind: LimitKind) => ({
    limit: async (key: string) => {
      calls.push({ kind, key });
      const n = (counts.get(`${kind}:${key}`) ?? 0) + 1;
      counts.set(`${kind}:${key}`, n);
      return { success: n <= allow, reset: Date.now() + 30_000, limit: allow, remaining: Math.max(0, allow - n), pending: Promise.resolve() } as never;
    },
  });
  return { calls, limiters: { auth: make("auth"), start: make("start"), api: make("api") } };
}

describe("the front door (M42)", () => {
  const saved: Record<string, string | undefined> = {};

  beforeEach(() => {
    for (const key of KEYS) saved[key] = process.env[key];
    setLimitersForTest(null);
  });
  afterEach(() => {
    session.signedIn = false;
    setLimitersForTest(undefined);
    vi.unstubAllGlobals();
    for (const [key, value] of Object.entries(saved)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  });

  describe("cross-site requests", () => {
    it("refuses a POST to /api or /auth from another origin", async () => {
      for (const path of ["/api/jobs/clear", "/auth/password", "/api/intake/run"]) {
        const response = await proxy(request(path, { method: "POST", headers: { origin: "https://evil.example" } }));
        expect(response.status).toBe(403);
        expect(await response.json()).toMatchObject({ error: { code: "CROSS_SITE" } });
      }
    });

    it("falls back to the Referer, and refuses an opaque origin", async () => {
      const viaReferer = await proxy(request("/api/jobs", { method: "DELETE", headers: { referer: "https://evil.example/page" } }));
      expect(viaReferer.status).toBe(403);
      const opaque = await proxy(request("/auth/magic", { method: "POST", headers: { origin: "null" } }));
      expect(opaque.status).toBe(403);
    });

    it("lets WERA's own pages, the public address, and a client with neither header through", async () => {
      process.env.WERA_PUBLIC_URL = "https://wera.example";
      const cases: Record<string, string>[] = [{ origin: "http://localhost:3000" }, { origin: "https://wera.example" }, { referer: "http://localhost:3000/jobs" }, {}];
      for (const headers of cases) {
        const response = await proxy(request("/api/jobs/clear", { method: "POST", headers }));
        expect(response.status).toBe(200);
      }
    });

    it("never checks a GET, so emailed links and the Supabase callback keep working", async () => {
      Object.assign(process.env, HOSTED);
      const response = await proxy(request("/auth/callback?code=abc", { headers: { origin: "https://evil.example" } }));
      expect(response.status).not.toBe(403);
    });
  });

  describe("request limits", () => {
    it("allows ten sign-in attempts a minute from one IP, and answers the eleventh with a 429 and Retry-After", async () => {
      Object.assign(process.env, HOSTED);
      const { limiters } = fakeLimiters(10);
      setLimitersForTest(limiters);
      const headers = { "x-forwarded-for": "203.0.113.7", origin: "http://localhost:3000" };
      const statuses = [];
      for (let i = 0; i < 10; i++) statuses.push((await proxy(request("/auth/password", { method: "POST", headers }))).status);
      expect(statuses.every((s) => s !== 429)).toBe(true);
      const last = await proxy(request("/auth/password", { method: "POST", headers }));
      expect(last.status).toBe(429);
      expect(Number(last.headers.get("retry-after"))).toBeGreaterThan(0);
      expect(await last.json()).toMatchObject({ error: { code: "RATE_LIMITED" } });
    });

    it("counts a signed-in API call against the account, and a search start against both limits", async () => {
      Object.assign(process.env, HOSTED);
      session.signedIn = true;
      const { calls, limiters } = fakeLimiters(100);
      setLimitersForTest(limiters);
      await proxy(request("/api/jobs"));
      await proxy(request("/api/intake/run", { method: "POST", headers: { origin: "http://localhost:3000" } }));
      expect(calls).toEqual([
        { kind: "api", key: "account:user-1" },
        { kind: "start", key: "account:user-1" },
        { kind: "api", key: "account:user-1" },
      ]);
    });

    it("uses the IP when nobody is signed in (self-hosted)", () => {
      const out = limitsFor(request("/api/jobs/import", { method: "POST", headers: { "x-forwarded-for": "198.51.100.2, 10.0.0.1" } }), null);
      expect(out).toEqual([
        { kind: "start", key: "ip:198.51.100.2" },
        { kind: "api", key: "ip:198.51.100.2" },
      ]);
      expect(limitsFor(request("/jobs"), null)).toEqual([]);
    });

    it("lets everything through when Redis isn't configured, or when the limiter fails", async () => {
      setLimitersForTest(null);
      expect((await proxy(request("/api/jobs"))).status).toBe(200);
      const broken = { limit: async () => Promise.reject(new Error("down")) };
      setLimitersForTest({ auth: broken, start: broken, api: broken });
      expect((await proxy(request("/api/jobs"))).status).toBe(200);
    });
  });

  describe("headers", () => {
    it("puts a fresh nonce in each response's CSP, and hands it to the page", async () => {
      const a = await proxy(request("/jobs"));
      const b = await proxy(request("/jobs"));
      const csp = a.headers.get("content-security-policy") ?? "";
      const nonce = /'nonce-([^']+)'/.exec(csp)?.[1];
      expect(nonce).toBeTruthy();
      expect(b.headers.get("content-security-policy")).not.toContain(nonce);
      expect(csp).toContain("frame-ancestors 'none'");
      expect(csp).toContain("https://challenges.cloudflare.com");
      expect(csp).toContain("https://eu.i.posthog.com");
      // The page renders with the nonce: Next.js reads the request's copy of the header.
      expect(a.headers.get("x-middleware-request-x-nonce")).toBe(nonce);
    });

    it("allows eval and the dev socket only in development, and upgrades requests only over https", () => {
      expect(contentSecurityPolicy("n")).not.toContain("unsafe-eval");
      expect(contentSecurityPolicy("n", { dev: true })).toContain("'unsafe-eval'");
      expect(contentSecurityPolicy("n")).not.toContain("upgrade-insecure-requests");
      expect(contentSecurityPolicy("n", { https: true })).toContain("upgrade-insecure-requests");
      expect(contentSecurityPolicy("n", { supabaseUrl: "https://x.supabase.co" })).toContain("wss://x.supabase.co");
    });

    it("sends HSTS, no framing, the referrer policy, nosniff and a Permissions-Policy on every path", async () => {
      const rules = await nextConfig.headers!();
      expect(rules).toEqual([{ source: "/:path*", headers: SECURITY_HEADERS }]);
      const names = Object.fromEntries(SECURITY_HEADERS.map((h) => [h.key, h.value]));
      expect(names["Strict-Transport-Security"]).toMatch(/max-age=\d+/);
      expect(names["X-Frame-Options"]).toBe("DENY");
      expect(names["Referrer-Policy"]).toBe("strict-origin-when-cross-origin");
      expect(names["X-Content-Type-Options"]).toBe("nosniff");
      expect(names["Permissions-Policy"]).toContain("camera=()");
    });
  });

  describe("Turnstile", () => {
    it("allows everything when it isn't set up", async () => {
      delete process.env.TURNSTILE_SECRET_KEY;
      const fetchSpy = vi.fn();
      vi.stubGlobal("fetch", fetchSpy);
      expect(await verifyTurnstile(null)).toBe(true);
      expect(fetchSpy).not.toHaveBeenCalled();
    });

    it("asks Cloudflare with the secret, the token and the IP, and believes its answer", async () => {
      process.env.TURNSTILE_SECRET_KEY = "secret-1";
      const fetchSpy = vi.fn(async () => Response.json({ success: true }));
      vi.stubGlobal("fetch", fetchSpy);
      expect(await verifyTurnstile("token-1", "203.0.113.7")).toBe(true);
      const [url, init] = fetchSpy.mock.calls[0] as unknown as [string, RequestInit];
      expect(url).toBe("https://challenges.cloudflare.com/turnstile/v0/siteverify");
      const body = init.body as URLSearchParams;
      expect([body.get("secret"), body.get("response"), body.get("remoteip")]).toEqual(["secret-1", "token-1", "203.0.113.7"]);
      fetchSpy.mockImplementation(async () => Response.json({ success: false, "error-codes": ["invalid-input-response"] }));
      expect(await verifyTurnstile("token-2")).toBe(false);
    });

    it("refuses a missing token, and Cloudflare not answering", async () => {
      process.env.TURNSTILE_SECRET_KEY = "secret-1";
      vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new Error("offline"))));
      expect(await verifyTurnstile("")).toBe(false);
      expect(await verifyTurnstile("token-1")).toBe(false);
    });
  });
});

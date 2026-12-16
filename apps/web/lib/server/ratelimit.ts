import "server-only";

import { Ratelimit } from "@upstash/ratelimit";
import { Redis } from "@upstash/redis";
import { NextResponse, type NextRequest } from "next/server";

// 15 Dec (M42): request limits at the front door (`proxy.ts`), in the Upstash Redis WERA already uses,
// over its REST API (UPSTASH_REDIS_REST_URL + UPSTASH_REDIS_REST_TOKEN). Three, each a sliding window:
//   - the auth forms (sign in, create, reset, sign-in link): 10 a minute per IP;
//   - starting a search or an import, which spend credits and model calls: 10 a minute per account;
//   - every /api call: 120 a minute per account (per IP when signed out or self-hosted).
// Over one, a 429 with Retry-After. Without the Upstash variables (dev, the demo, self-hosted) nothing
// is limited, and a Redis that doesn't answer within a second lets the request through: a limiter that
// fails closed would take WERA down with Redis. The agent keeps its own limit behind this one.

export type LimitKind = "auth" | "start" | "api";

const RULES: Record<LimitKind, { tokens: number; window: `${number} s` }> = {
  auth: { tokens: 10, window: "60 s" },
  start: { tokens: 10, window: "60 s" },
  api: { tokens: 120, window: "60 s" },
};

// The routes that start a search or an import (POST only). 15 Dec (M49): and "Improve with Luna", a
// whole-CV model call.
const START_ROUTES = [
  /^\/api\/intake\/(run|score-more|rescore)$/,
  /^\/api\/jobs\/(import|recheck)$/,
  /^\/api\/jobs\/previews\/read$/,
  /^\/api\/cv\/(import|parse|upload|improve)$/,
];

const MUTATING = new Set(["POST", "PUT", "PATCH", "DELETE"]);

type Limiter = Pick<Ratelimit, "limit">;
let limiters: Record<LimitKind, Limiter> | null | undefined;

function build(): Record<LimitKind, Limiter> | null {
  const url = process.env.UPSTASH_REDIS_REST_URL?.trim();
  const token = process.env.UPSTASH_REDIS_REST_TOKEN?.trim();
  if (!url || !token) return null;
  const redis = new Redis({ url, token });
  const make = (kind: LimitKind) =>
    new Ratelimit({
      redis,
      limiter: Ratelimit.slidingWindow(RULES[kind].tokens, RULES[kind].window),
      prefix: `wera:rl:${kind}`,
      // A blocked caller is remembered in memory until its window resets, so a flood costs no Redis calls.
      ephemeralCache: new Map(),
      timeout: 1000,
      analytics: false,
    });
  return { auth: make("auth"), start: make("start"), api: make("api") };
}

function configured(): Record<LimitKind, Limiter> | null {
  if (limiters === undefined) limiters = build();
  return limiters;
}

/** Tests only: swap the limiters (null: none configured; undefined: read the environment again). */
export function setLimitersForTest(value: Record<LimitKind, Limiter> | null | undefined): void {
  limiters = value;
}

/** The caller's IP, as the proxy in front of WERA reports it (ngrok and most hosts set X-Forwarded-For). */
export function clientIp(request: Request): string {
  return request.headers.get("x-forwarded-for")?.split(",")[0]?.trim() || request.headers.get("x-real-ip")?.trim() || "unknown";
}

/** Which limits a request counts against, and under which key. */
export function limitsFor(request: NextRequest, account: string | null): { kind: LimitKind; key: string }[] {
  const { pathname } = request.nextUrl;
  const method = request.method.toUpperCase();
  const ip = `ip:${clientIp(request)}`;
  const who = account ? `account:${account}` : ip;
  const out: { kind: LimitKind; key: string }[] = [];
  if (MUTATING.has(method) && pathname.startsWith("/auth/") && pathname !== "/auth/signout") out.push({ kind: "auth", key: ip });
  if (method === "POST" && START_ROUTES.some((re) => re.test(pathname))) out.push({ kind: "start", key: who });
  if (pathname.startsWith("/api/")) out.push({ kind: "api", key: who });
  return out;
}

/** A 429 when the request is over a limit, else null. Never throws: a limiter that fails lets it through. */
export async function rateLimited(request: NextRequest, account: string | null): Promise<NextResponse | null> {
  const all = configured();
  if (!all) return null;
  for (const { kind, key } of limitsFor(request, account)) {
    let result: { success: boolean; reset: number };
    try {
      result = await all[kind].limit(key);
    } catch {
      continue;
    }
    if (result.success) continue;
    const retryAfter = Math.max(1, Math.ceil((result.reset - Date.now()) / 1000));
    const message = kind === "auth" ? "Too many sign-in attempts just now. Try again in a minute." : "Too many requests just now. Try again in a minute.";
    return NextResponse.json(
      { error: { code: "RATE_LIMITED", message } },
      { status: 429, headers: { "Retry-After": String(retryAfter), "Cache-Control": "no-store" } },
    );
  }
  return null;
}

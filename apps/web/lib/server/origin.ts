import "server-only";

import { NextResponse, type NextRequest } from "next/server";

import { publicUrl } from "./env";

// 15 Dec (M42): cross-site request forgery. A mutating request to /api or /auth must come from WERA's own
// pages: its Origin (or, without one, its Referer) must be this app's. The session cookie is SameSite=Lax,
// which already keeps it off most cross-site POSTs; this is the check that doesn't depend on the browser.
//
// A request with neither header is let through: browsers send Origin on every POST, PUT, PATCH and DELETE,
// so only a non-browser client omits both (`scripts/sign-in.mjs`, curl), and it has no victim's cookies.
// GETs are never checked, so the emailed links and the Supabase callbacks keep working.

const MUTATING = new Set(["POST", "PUT", "PATCH", "DELETE"]);

function originOf(value: string | null): string | null {
  if (!value) return null;
  try {
    return new URL(value).origin;
  } catch {
    return "invalid";
  }
}

/** The origins WERA's own pages are served from: the public address, and the address this request came to. */
export function ownOrigins(request: NextRequest): Set<string> {
  const own = new Set([request.nextUrl.origin]);
  const pub = originOf(publicUrl());
  if (pub && pub !== "invalid") own.add(pub);
  return own;
}

/** A 403 for a cross-site mutating request to /api or /auth, else null. */
export function crossSiteRefusal(request: NextRequest): NextResponse | null {
  if (!MUTATING.has(request.method.toUpperCase())) return null;
  const { pathname } = request.nextUrl;
  if (!pathname.startsWith("/api/") && !pathname.startsWith("/auth/")) return null;
  const origin = request.headers.get("origin");
  // "null" is an opaque origin (a sandboxed frame, a data: page): never WERA's own.
  const from = origin === "null" ? "invalid" : originOf(origin) ?? originOf(request.headers.get("referer"));
  if (from === null || ownOrigins(request).has(from)) return null;
  return NextResponse.json(
    { error: { code: "CROSS_SITE", message: "This request didn't come from WERA's own pages." } },
    { status: 403, headers: { "Cache-Control": "no-store" } },
  );
}

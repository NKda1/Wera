import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { contentSecurityPolicy, makeNonce } from "./lib/securityHeaders";
import { hostedMode, publicUrl, supabaseConfig, supabaseCookieOptions } from "./lib/server/env";
import { crossSiteRefusal } from "./lib/server/origin";
import { rateLimited } from "./lib/server/ratelimit";

// Hosted WERA only (Phase 3, M2). Every request refreshes the person's Supabase session, and a request
// with no session is sent to sign in. Self-hosted, this does nothing: there is no sign-in.

// The only paths that need no session, besides the landing page (`/`, matched exactly below): the
// sign-in page, the routes its forms post to, and the emailed links. Emailed links land on
// /auth/confirm (1 Dec); /auth/callback stays for `?code=` sign-ins.
// 4 Dec (M16): /email holds the images emails load (`public/email/logo.png`), fetched by mail clients
// that have no session.
// 5 Dec: /auth/magic (the sign-in link form); /email/off and /email/unsubscribe, the new-jobs email's
// off switch, which a signed token authorises instead of a session.
// 15 Dec (M43): the legal pages, which anyone must be able to read before signing up.
const OPEN = ["/login", "/auth/confirm", "/auth/callback", "/auth/password", "/auth/reset", "/auth/resend", "/auth/magic", "/email", "/privacy", "/terms", "/subprocessors"];

// 15 Dec (M42): the front door. Before anything else, a cross-site POST/PUT/PATCH/DELETE to /api or /auth
// is refused (`origin.ts`). Every response then carries a Content-Security-Policy with a nonce made for it:
// Next.js reads the nonce from the request's copy of the header and puts it on its own scripts, and the
// layout reads `x-nonce` for the theme script. The rate limits (`ratelimit.ts`) run once the account is
// known: by account when signed in, by IP otherwise.
export async function proxy(request: NextRequest) {
  const refused = crossSiteRefusal(request);
  if (refused) return refused;
  const nonce = makeNonce();
  const csp = contentSecurityPolicy(nonce, {
    dev: process.env.NODE_ENV === "development",
    https: publicUrl().startsWith("https://"),
    supabaseUrl: process.env.NEXT_PUBLIC_SUPABASE_URL?.trim() || null,
  });
  request.headers.set("x-nonce", nonce);
  request.headers.set("content-security-policy", csp);
  const response = await route(request);
  response.headers.set("Content-Security-Policy", csp);
  return response;
}

async function route(request: NextRequest): Promise<NextResponse> {
  // `{ request }` (15 Dec): so the page renders with the nonce headers set above.
  if (!hostedMode()) return (await rateLimited(request, null)) ?? NextResponse.next({ request });

  const { url, key } = supabaseConfig();
  let response = NextResponse.next({ request });
  const supabase = createServerClient(url, key, {
    cookieOptions: supabaseCookieOptions(),
    cookies: {
      getAll: () => request.cookies.getAll(),
      setAll: (toSet, headers = {}) => {
        for (const { name, value } of toSet) request.cookies.set(name, value);
        response = NextResponse.next({ request });
        for (const { name, value, options } of toSet) response.cookies.set(name, value, options);
        for (const [name, value] of Object.entries(headers)) response.headers.set(name, value);
      },
    },
  });

  // `getClaims` checks the token's signature on each call, so a forged cookie is not a session.
  const { data } = await supabase.auth.getClaims();
  const { pathname } = request.nextUrl;
  const tooMany = await rateLimited(request, typeof data?.claims?.sub === "string" ? data.claims.sub : null);
  if (tooMany) {
    // Keep any session cookies the refresh just wrote, as the redirect below does.
    for (const cookie of response.cookies.getAll()) tooMany.cookies.set(cookie);
    for (const name of ["Cache-Control", "Expires", "Pragma"]) {
      const value = response.headers.get(name);
      if (value) tooMany.headers.set(name, value);
    }
    return tooMany;
  }
  if (data?.claims) {
    // A signed-in page is never kept by the browser (3 Dec), so Back after signing out can't show it.
    if (!pathname.startsWith("/api/") && !pathname.startsWith("/_next")) response.headers.set("Cache-Control", "private, no-store");
    return response;
  }

  // The landing page, and only it (3 Dec): "/" in OPEN would match every path through its `${path}/` test.
  if (pathname === "/") return response;
  if (OPEN.some((path) => pathname === path || pathname.startsWith(`${path}/`))) return response;

  if (pathname.startsWith("/api/")) {
    return NextResponse.json({ error: { code: "SIGN_IN_REQUIRED", message: "Sign in to use WERA." } }, { status: 401 });
  }
  const login = request.nextUrl.clone();
  login.pathname = "/login";
  login.search = `?next=${encodeURIComponent(pathname)}`;
  const redirect = NextResponse.redirect(login);
  // Keep any session cookies the refresh just wrote, or the next request would sign the person out.
  for (const cookie of response.cookies.getAll()) redirect.cookies.set(cookie);
  for (const name of ["Cache-Control", "Expires", "Pragma"]) {
    const value = response.headers.get(name);
    if (value) redirect.headers.set(name, value);
  }
  return redirect;
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|icon.svg|apple-icon.png).*)"],
};

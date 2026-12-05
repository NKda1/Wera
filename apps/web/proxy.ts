import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { hostedMode, supabaseConfig } from "./lib/server/env";

// Hosted WERA only (Phase 3, M2). Every request refreshes the person's Supabase session, and a request
// with no session is sent to sign in. Self-hosted, this does nothing: there is no sign-in.

// The only paths that need no session, besides the landing page (`/`, matched exactly below): the
// sign-in page, the routes its forms post to, and the emailed links. Emailed links land on
// /auth/confirm (1 Dec); /auth/callback stays for `?code=` sign-ins.
// 4 Dec (M16): /email holds the images emails load (`public/email/logo.png`), fetched by mail clients
// that have no session.
// 5 Dec: /auth/magic (the sign-in link form); /email/off and /email/unsubscribe, the new-jobs email's
// off switch, which a signed token authorises instead of a session.
const OPEN = ["/login", "/auth/confirm", "/auth/callback", "/auth/password", "/auth/reset", "/auth/resend", "/auth/magic", "/email"];

export async function proxy(request: NextRequest) {
  if (!hostedMode()) return NextResponse.next();

  const { url, key } = supabaseConfig();
  let response = NextResponse.next({ request });
  const supabase = createServerClient(url, key, {
    cookies: {
      getAll: () => request.cookies.getAll(),
      setAll: (toSet) => {
        for (const { name, value } of toSet) request.cookies.set(name, value);
        response = NextResponse.next({ request });
        for (const { name, value, options } of toSet) response.cookies.set(name, value, options);
      },
    },
  });

  // `getClaims` checks the token's signature on each call, so a forged cookie is not a session.
  const { data } = await supabase.auth.getClaims();
  const { pathname } = request.nextUrl;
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
  return redirect;
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico|icon.svg|apple-icon.png).*)"],
};

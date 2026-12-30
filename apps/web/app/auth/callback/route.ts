import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { localPath, publicUrl, supabaseConfig, supabaseCookieOptions } from "@/lib/server/env";

// A link with a one-time `?code=` lands here, and the code is exchanged for a session. The session's
// cookies are written onto the redirect itself: a cookie set on some other response would be lost.
// Emails now go through /auth/confirm instead (1 Dec), since a code only works in the browser that
// asked for it; this stays for sign-in providers (OAuth), which come back with a code.
export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const code = searchParams.get("code");
  const landing = localPath(searchParams.get("next"), "/jobs");

  const response = NextResponse.redirect(new URL(landing, publicUrl()));
  if (!code) return NextResponse.redirect(new URL("/login?error=link", publicUrl()));

  const { url, key } = supabaseConfig();
  const supabase = createServerClient(url, key, {
    cookieOptions: supabaseCookieOptions(),
    cookies: {
      getAll: () => request.cookies.getAll(),
      setAll: (toSet, headers = {}) => {
        for (const { name, value, options } of toSet) response.cookies.set(name, value, options);
        for (const [name, value] of Object.entries(headers)) response.headers.set(name, value);
      },
    },
  });
  const { error } = await supabase.auth.exchangeCodeForSession(code);
  if (error) return NextResponse.redirect(new URL("/login?error=link", publicUrl()));
  return response;
}

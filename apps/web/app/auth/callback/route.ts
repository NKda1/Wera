import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { publicUrl, supabaseConfig } from "@/lib/server/env";

// The emailed link lands here with a one-time code. It is exchanged for a session, and the session's
// cookies are written onto the redirect itself: a cookie set on some other response would be lost.
export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const code = searchParams.get("code");
  const next = searchParams.get("next") ?? "/jobs";
  const landing = next.startsWith("/") && !next.startsWith("//") ? next : "/jobs";

  const response = NextResponse.redirect(new URL(landing, publicUrl()));
  if (!code) return NextResponse.redirect(new URL("/login?error=link", publicUrl()));

  const { url, key } = supabaseConfig();
  const supabase = createServerClient(url, key, {
    cookies: {
      getAll: () => request.cookies.getAll(),
      setAll: (toSet) => {
        for (const { name, value, options } of toSet) response.cookies.set(name, value, options);
      },
    },
  });
  const { error } = await supabase.auth.exchangeCodeForSession(code);
  if (error) return NextResponse.redirect(new URL("/login?error=link", publicUrl()));
  return response;
}

import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { publicUrl, supabaseConfig, supabaseCookieOptions } from "@/lib/server/env";

// Ends the session here and clears its cookies on the redirect that follows. A 303, so the browser
// follows the form's POST with a GET of the landing page.
//
// Signing out always signs out here (3 Dec). Supabase is asked to end every session of the account
// ("global"), but if it can't (no session, network, an error) the person still leaves signed out:
// every `sb-` cookie the browser sent is expired on the redirect, whatever Supabase said.
export async function POST(request: NextRequest) {
  const response = NextResponse.redirect(new URL("/", publicUrl()), { status: 303 });
  response.headers.set("Cache-Control", "no-store");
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
  try {
    await supabase.auth.signOut({ scope: "global" });
  } catch {
    // Cleared below regardless.
  }
  for (const { name } of request.cookies.getAll()) {
    if (name.startsWith("sb-")) response.cookies.set(name, "", { maxAge: 0, path: "/" });
  }
  return response;
}

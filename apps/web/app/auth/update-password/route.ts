import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { publicUrl, supabaseConfig, supabaseCookieOptions } from "@/lib/server/env";

// Password reset, step two: the person arrives here with a session from the emailed link and sets
// a new password. Without a session the proxy has already sent them to sign in. The same form changes
// the password of someone signed in, from Settings (3 Dec).

// Why Supabase refused the new password (3 Dec). A session it no longer accepts means the reset link's
// sign-in has run out, and a fresh link is the way back.
function reason(code: string | undefined, name: string | undefined): string {
  if (code === "same_password") return "same";
  if (code === "weak_password") return "weak";
  if (code === "reauthentication_needed" || code === "session_not_found" || code === "session_expired") return "expired";
  if (name === "AuthSessionMissingError") return "expired";
  return "update";
}

export async function POST(request: NextRequest) {
  const form = await request.formData();
  const password = String(form.get("password") ?? "");
  const confirm = String(form.get("confirm") ?? "");
  // 5 Dec: an invited person setting their first password goes on to onboarding.
  const invited = form.get("invited") === "1";

  const back = (error: string) =>
    NextResponse.redirect(new URL(`/reset-password?${invited ? "invited=1&" : ""}error=${error}`, publicUrl()), { status: 303 });
  if (password !== confirm) return back("mismatch");
  if (password.length < 8) return back("short");

  const response = NextResponse.redirect(new URL(invited ? "/onboarding" : "/jobs?notice=password", publicUrl()), { status: 303 });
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

  const { error } = await supabase.auth.updateUser({ password });
  if (error) return back(reason(error.code, error.name));
  return response;
}

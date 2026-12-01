import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { publicUrl, supabaseConfig } from "@/lib/server/env";

// Password reset, step one: email the person a link. The link goes through /auth/callback, which
// exchanges it for a session, and then lands on /reset-password to choose the new password.

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export async function POST(request: NextRequest) {
  const form = await request.formData();
  const email = String(form.get("email") ?? "").trim().toLowerCase();

  const back = (error: string) => NextResponse.redirect(new URL(`/login?mode=reset&error=${error}`, publicUrl()), { status: 303 });
  if (!EMAIL.test(email)) return back("invalid");

  const response = NextResponse.redirect(new URL("/login?mode=reset&error=sent", publicUrl()), { status: 303 });
  const { url, key } = supabaseConfig();
  const supabase = createServerClient(url, key, {
    cookies: {
      getAll: () => request.cookies.getAll(),
      setAll: (toSet) => {
        for (const { name, value, options } of toSet) response.cookies.set(name, value, options);
      },
    },
  });

  // Supabase reports success whether or not the address has an account, so a failure here is a send
  // problem, and the page never reveals which emails are registered.
  const { error } = await supabase.auth.resetPasswordForEmail(email, {
    redirectTo: `${publicUrl()}/auth/callback?next=${encodeURIComponent("/reset-password")}`,
  });
  if (error) return back("reset");
  return response;
}

import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { publicUrl, supabaseConfig, supabaseCookieOptions } from "@/lib/server/env";

// Password reset, step one: email the person a link. The link goes through /auth/confirm, which checks
// its token hash on any device (1 Dec), and then lands on /reset-password to choose the new password.

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

// Why the email couldn't go (1 Dec). Neither message says whether the address has an account.
function reason(code: string | undefined): string {
  if (code === "email_address_not_authorized") return "mailer";
  if (code === "over_email_send_rate_limit" || code === "over_request_rate_limit") return "ratelimit";
  return "reset";
}

export async function POST(request: NextRequest) {
  const form = await request.formData();
  const email = String(form.get("email") ?? "").trim().toLowerCase();

  const back = (error: string) => NextResponse.redirect(new URL(`/login?mode=reset&error=${error}`, publicUrl()), { status: 303 });
  if (!EMAIL.test(email)) return back("invalid");

  const response = NextResponse.redirect(new URL("/login?mode=reset&error=sent", publicUrl()), { status: 303 });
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

  // Supabase reports success whether or not the address has an account, so a failure here is a send
  // problem, and the page never reveals which emails are registered.
  const { error } = await supabase.auth.resetPasswordForEmail(email, {
    redirectTo: `${publicUrl()}/auth/confirm?next=${encodeURIComponent("/reset-password")}`,
  });
  if (error) return back(reason(error.code));
  return response;
}

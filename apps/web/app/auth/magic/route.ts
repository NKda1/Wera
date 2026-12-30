import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { localPath, publicUrl, supabaseConfig, supabaseCookieOptions } from "@/lib/server/env";
import { clientIp } from "@/lib/server/ratelimit";
import { TURNSTILE_FIELD, verifyTurnstile } from "@/lib/server/turnstile";

// Sign in with an emailed link instead of a password (5 Dec). The link (`supabase/templates/
// magic-link.html`) goes through /auth/confirm like every other emailed link, and on to the jobs.
// It never creates an account: someone without one is told the same as someone with one, so the
// page doesn't reveal which addresses are registered.

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function reason(code: string | undefined): string | null {
  if (code === "email_address_not_authorized") return "mailer";
  if (code === "over_email_send_rate_limit" || code === "over_request_rate_limit") return "ratelimit";
  // No account for the address (Supabase refuses to sign it up): answered as sent.
  if (code === "otp_disabled" || code === "signup_disabled" || code === "user_not_found") return null;
  return "magic";
}

export async function POST(request: NextRequest) {
  const form = await request.formData();
  const email = String(form.get("email") ?? "").trim().toLowerCase();
  const next = localPath(String(form.get("next") ?? ""), "/jobs");

  const back = (error: string) => NextResponse.redirect(new URL(`/login?mode=link&error=${error}`, publicUrl()), { status: 303 });
  if (!EMAIL.test(email)) return back("invalid-email");
  // 15 Dec (M42): the bot check (Turnstile; allowed when it isn't set up), before any email is sent.
  if (!(await verifyTurnstile(String(form.get(TURNSTILE_FIELD) ?? ""), clientIp(request)))) return back("bot");

  const response = back("sent-link");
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

  const { error } = await supabase.auth.signInWithOtp({
    email,
    options: { shouldCreateUser: false, emailRedirectTo: `${publicUrl()}/auth/confirm?next=${encodeURIComponent(next)}` },
  });
  const why = error ? reason(error.code) : null;
  return why ? back(why) : response;
}

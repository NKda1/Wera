import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { publicUrl, supabaseConfig, supabaseCookieOptions } from "@/lib/server/env";

// Sends the sign-up confirmation link again (1 Dec), for someone whose sign-in was refused because the
// address isn't confirmed yet. The link goes through /auth/confirm, like the first one.

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function reason(code: string | undefined): string {
  if (code === "email_address_not_authorized") return "mailer";
  if (code === "over_email_send_rate_limit" || code === "over_request_rate_limit") return "ratelimit";
  return "resend";
}

export async function POST(request: NextRequest) {
  const form = await request.formData();
  const email = String(form.get("email") ?? "").trim().toLowerCase();

  const back = (error: string) => NextResponse.redirect(new URL(`/login?error=${error}`, publicUrl()), { status: 303 });
  if (!EMAIL.test(email)) return back("invalid");

  const response = back("sent-confirm");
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

  const { error } = await supabase.auth.resend({
    type: "signup",
    email,
    options: { emailRedirectTo: `${publicUrl()}/auth/confirm?next=${encodeURIComponent("/onboarding")}` },
  });
  if (error) return back(reason(error.code));
  return response;
}

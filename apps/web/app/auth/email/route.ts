import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { publicUrl, supabaseConfig, supabaseCookieOptions } from "@/lib/server/env";

// Change the sign-in email, from Settings (5 Dec). Supabase emails a confirmation link
// (`supabase/templates/email-change.html`) — to both addresses when secure email change is on — and
// the address changes once it's confirmed; the link lands on /settings through /auth/confirm. The
// agent picks the new address up from the session on the next request (`ensure_account`), so the
// new-jobs email follows it. Without a session the proxy has already sent the person to sign in.

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function reason(code: string | undefined): string {
  if (code === "email_exists" || code === "user_already_exists") return "email-taken";
  if (code === "email_address_invalid" || code === "validation_failed") return "email-invalid";
  if (code === "over_email_send_rate_limit" || code === "over_request_rate_limit") return "email-ratelimit";
  if (code === "session_not_found" || code === "session_expired") return "email-signin";
  return "email-failed";
}

export async function POST(request: NextRequest) {
  const form = await request.formData();
  const email = String(form.get("email") ?? "").trim().toLowerCase();

  const back = (notice: string) => NextResponse.redirect(new URL(`/settings?notice=${notice}`, publicUrl()), { status: 303 });
  if (!EMAIL.test(email)) return back("email-invalid");

  const response = back("email-sent");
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

  const { data } = await supabase.auth.getUser();
  if (!data?.user) return back("email-signin");
  if ((data.user.email ?? "").toLowerCase() === email) return back("email-same");

  const { error } = await supabase.auth.updateUser(
    { email },
    { emailRedirectTo: `${publicUrl()}/auth/confirm?next=${encodeURIComponent("/settings?notice=email-changed")}` },
  );
  if (error) return back(reason(error.code));
  return response;
}

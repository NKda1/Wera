import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { localPath, publicUrl, supabaseConfig, supabaseCookieOptions } from "@/lib/server/env";

// The emailed link for confirming an account or resetting a password lands here (1 Dec). It carries a
// token hash, checked here on the server with `verifyOtp`, so the link works on any device. The older
// `?code=` link (/auth/callback) only works in the browser that asked for it, and beta testers open
// their email on a phone. The session's cookies are written onto the redirect itself.
//
// Every link form is accepted (3 Dec). Supabase's default email template links to its own /verify,
// which comes back here with `?code=` (PKCE) rather than a token hash, so reset links bounced to sign
// in and nobody reached the new-password form. A code is exchanged as /auth/callback does; it works in
// the browser that asked for the email, which holds the verifier cookie. A link Supabase refused
// itself (used, expired) comes back with `?error=` and its own code, and goes to sign in.

const TYPES = ["email", "signup", "recovery", "invite", "email_change", "magiclink"] as const;
type OtpType = (typeof TYPES)[number];

function isOtpType(value: string | null): value is OtpType {
  return TYPES.includes(value as OtpType);
}

// The sign-in page has one message for a link that didn't work, `link` ("expired or was already
// used. Ask for a new one."), which fits whatever Supabase says went wrong.
const failed = () => NextResponse.redirect(new URL("/login?error=link", publicUrl()));

export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  if (searchParams.get("error") || searchParams.get("error_code")) return failed();

  const tokenHash = searchParams.get("token_hash");
  const type = searchParams.get("type");
  const code = searchParams.get("code");
  const otp = tokenHash && isOtpType(type) ? { type, token_hash: tokenHash } : null;
  if (!otp && !code) return failed();

  // A reset link goes on to choose the new password; anything else to the jobs. A `?code=` link
  // doesn't say which kind it is, so it relies on `next` (/auth/reset always sends one).
  const landing = localPath(searchParams.get("next"), otp?.type === "recovery" ? "/reset-password" : "/jobs");
  const response = NextResponse.redirect(new URL(landing, publicUrl()));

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
  const { error } = otp ? await supabase.auth.verifyOtp(otp) : await supabase.auth.exchangeCodeForSession(code!);
  if (error) return failed();
  return response;
}

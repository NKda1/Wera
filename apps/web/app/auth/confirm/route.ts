import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { localPath, publicUrl, supabaseConfig } from "@/lib/server/env";

// The emailed link for confirming an account or resetting a password lands here (1 Dec). It carries a
// token hash, checked here on the server with `verifyOtp`, so the link works on any device. The older
// `?code=` link (/auth/callback) only works in the browser that asked for it, and beta testers open
// their email on a phone. The session's cookies are written onto the redirect itself.

const TYPES = ["email", "signup", "recovery", "invite", "email_change", "magiclink"] as const;
type OtpType = (typeof TYPES)[number];

function isOtpType(value: string | null): value is OtpType {
  return TYPES.includes(value as OtpType);
}

export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const tokenHash = searchParams.get("token_hash");
  const type = searchParams.get("type");
  if (!tokenHash || !isOtpType(type)) return NextResponse.redirect(new URL("/login?error=link", publicUrl()));

  // A reset link goes on to choose the new password; anything else to the jobs.
  const landing = localPath(searchParams.get("next"), type === "recovery" ? "/reset-password" : "/jobs");
  const response = NextResponse.redirect(new URL(landing, publicUrl()));

  const { url, key } = supabaseConfig();
  const supabase = createServerClient(url, key, {
    cookies: {
      getAll: () => request.cookies.getAll(),
      setAll: (toSet) => {
        for (const { name, value, options } of toSet) response.cookies.set(name, value, options);
      },
    },
  });
  const { error } = await supabase.auth.verifyOtp({ type, token_hash: tokenHash });
  if (error) return NextResponse.redirect(new URL("/login?error=link", publicUrl()));
  return response;
}

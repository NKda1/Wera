import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { localPath, publicUrl, supabaseConfig, supabaseCookieOptions } from "@/lib/server/env";
import { onboardingNext, studyField } from "@/lib/studyFields";
import { clientIp } from "@/lib/server/ratelimit";
import { TURNSTILE_FIELD, verifyTurnstile } from "@/lib/server/turnstile";

// Password sign-in and account creation (30 Nov). The sign-in form posts here, and so does the test
// script (`scripts/sign-in.mjs`): the same route, the same cookies. The session cookies are written onto
// the redirect itself, so the browser (or the script) keeps them.

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

// Supabase's error code, as the message the sign-in page shows (1 Dec). A blanket "couldn't create the
// account" hid real causes, such as the built-in mailer refusing addresses outside the project's team.
function reason(code: string | undefined, intent: "create" | "signin"): string {
  switch (code) {
    case "email_address_not_authorized":
      return "mailer";
    case "over_email_send_rate_limit":
      return "ratelimit";
    case "over_request_rate_limit":
      // Signing in sends no email, so too many tries there is its own message.
      return intent === "create" ? "ratelimit" : "busy";
    case "weak_password":
      return "weak";
    case "email_not_confirmed":
      return "unconfirmed";
    case "user_already_exists":
    case "email_exists":
      return "exists";
    default:
      return intent;
  }
}

export async function POST(request: NextRequest) {
  const form = await request.formData();
  const email = String(form.get("email") ?? "").trim().toLowerCase();
  const password = String(form.get("password") ?? "");
  const intent = form.get("intent") === "create" ? "create" : "signin";
  const next = localPath(String(form.get("next") ?? ""), "/jobs");
  // 19 Dec: "What did you study?" from the landing page; only a known field is kept.
  const field = studyField(String(form.get("field") ?? ""))?.id;

  // Back to the form, which refills the email (and, creating, the field) rather than starting over.
  const back = (error: string) => {
    const q = new URLSearchParams({ error, mode: intent, next });
    if (intent === "create" && email) q.set("email", email);
    if (intent === "create" && field) q.set("field", field);
    return NextResponse.redirect(new URL(`/login?${q}`, publicUrl()), { status: 303 });
  };
  if (!EMAIL.test(email) || password.length < 8) return back("invalid");
  // 15 Dec (M42): the bot check, on creating an account only (Turnstile; allowed when it isn't set up).
  if (intent === "create" && !(await verifyTurnstile(String(form.get(TURNSTILE_FIELD) ?? ""), clientIp(request)))) return back("bot");

  const response = NextResponse.redirect(new URL(next, publicUrl()), { status: 303 });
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

  if (intent === "create") {
    // The confirmation link comes back through /auth/confirm, which checks its token hash on any device
    // (1 Dec), and a new account goes on to set itself up.
    const { data, error } = await supabase.auth.signUp({
      email,
      password,
      options: {
        emailRedirectTo: `${publicUrl()}/auth/confirm?next=${encodeURIComponent(onboardingNext(field))}`,
        // WERA's confirmation email links to /onboarding itself (`email/auth_templates.py`), so the field
        // is also kept on the user, where onboarding reads it (`onboardingField`).
        ...(field ? { data: { study_field: field } } : {}),
      },
    });
    if (error) return back(reason(error.code, intent));
    // With confirmation on, Supabase answers an address that already has an account with a stand-in
    // user that has no identities, and sends no email. Say so, rather than "check your email".
    if (data.user && data.user.identities?.length === 0) return back("exists");
    // With email confirmation on in the project, there is no session until the address is confirmed.
    if (!data.session) return back("confirm");
    return response;
  }

  const { error } = await supabase.auth.signInWithPassword({ email, password });
  if (error) return back(reason(error.code, intent));
  return response;
}

import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { publicUrl, supabaseConfig } from "@/lib/server/env";

// Password sign-in and account creation (30 Nov). The sign-in form posts here, and so does the test
// script (`scripts/sign-in.mjs`): the same route, the same cookies. The session cookies are written onto
// the redirect itself, so the browser (or the script) keeps them.

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function safeNext(value: string): string {
  return value.startsWith("/") && !value.startsWith("//") ? value : "/jobs";
}

export async function POST(request: NextRequest) {
  const form = await request.formData();
  const email = String(form.get("email") ?? "").trim().toLowerCase();
  const password = String(form.get("password") ?? "");
  const intent = form.get("intent") === "create" ? "create" : "signin";
  const next = safeNext(String(form.get("next") ?? "/jobs"));

  const back = (error: string) =>
    NextResponse.redirect(
      new URL(`/login?error=${error}&mode=${intent}&next=${encodeURIComponent(next)}`, publicUrl()),
      { status: 303 },
    );
  if (!EMAIL.test(email) || password.length < 8) return back("invalid");

  const response = NextResponse.redirect(new URL(next, publicUrl()), { status: 303 });
  const { url, key } = supabaseConfig();
  const supabase = createServerClient(url, key, {
    cookies: {
      getAll: () => request.cookies.getAll(),
      setAll: (toSet) => {
        for (const { name, value, options } of toSet) response.cookies.set(name, value, options);
      },
    },
  });

  if (intent === "create") {
    // The confirmation link must come back through /auth/callback, which exchanges its code for a session.
    const { data, error } = await supabase.auth.signUp({
      email,
      password,
      options: { emailRedirectTo: `${publicUrl()}/auth/callback?next=${encodeURIComponent(next)}` },
    });
    if (error) return back("create");
    // With email confirmation on in the project, there is no session until the address is confirmed.
    if (!data.session) return back("confirm");
    return response;
  }

  const { error } = await supabase.auth.signInWithPassword({ email, password });
  if (error) return back("signin");
  return response;
}

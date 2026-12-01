import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { publicUrl, supabaseConfig } from "@/lib/server/env";

// Password reset, step two: the person arrives here with a session from the emailed link and sets
// a new password. Without a session the proxy has already sent them to sign in.

export async function POST(request: NextRequest) {
  const form = await request.formData();
  const password = String(form.get("password") ?? "");

  const back = (error: string) => NextResponse.redirect(new URL(`/reset-password?error=${error}`, publicUrl()), { status: 303 });
  if (password.length < 8) return back("short");

  const response = NextResponse.redirect(new URL("/jobs", publicUrl()), { status: 303 });
  const { url, key } = supabaseConfig();
  const supabase = createServerClient(url, key, {
    cookies: {
      getAll: () => request.cookies.getAll(),
      setAll: (toSet) => {
        for (const { name, value, options } of toSet) response.cookies.set(name, value, options);
      },
    },
  });

  const { error } = await supabase.auth.updateUser({ password });
  if (error) return back("update");
  return response;
}

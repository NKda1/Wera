import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { publicUrl, supabaseConfig } from "@/lib/server/env";

// Ends the session here and clears its cookies on the redirect that follows. A 303, so the browser
// follows the form's POST with a GET of the sign-in page.
export async function POST(request: NextRequest) {
  const response = NextResponse.redirect(new URL("/login", publicUrl()), { status: 303 });
  const { url, key } = supabaseConfig();
  const supabase = createServerClient(url, key, {
    cookies: {
      getAll: () => request.cookies.getAll(),
      setAll: (toSet) => {
        for (const { name, value, options } of toSet) response.cookies.set(name, value, options);
      },
    },
  });
  await supabase.auth.signOut();
  return response;
}

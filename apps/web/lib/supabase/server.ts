import "server-only";

import { createServerClient } from "@supabase/ssr";
import { cookies } from "next/headers";

import { supabaseConfig, supabaseCookieOptions } from "../server/env";

// A Supabase client for this request, reading and writing the session cookies. In a server component
// the cookies can't be written, so a refresh there is dropped; `proxy.ts` refreshes the session on
// every request, which is what keeps it alive.
export async function supabaseServer() {
  const store = await cookies();
  const { url, key } = supabaseConfig();
  return createServerClient(url, key, {
    cookieOptions: supabaseCookieOptions(),
    cookies: {
      getAll: () => store.getAll(),
      setAll: (toSet) => {
        try {
          for (const { name, value, options } of toSet) store.set(name, value, options);
        } catch {
          // Read-only context (a server component): the proxy writes the refreshed session instead.
        }
      },
    },
  });
}

import "server-only";

import { supabaseServer } from "../supabase/server";
import { hostedMode } from "./env";
import { ApiError } from "./http";

// Who is asking, as the server can prove it. Hosted, that is the Supabase session, checked on every
// call: `getClaims` verifies the token's signature rather than trusting the cookie. Self-hosted there
// is one account, the local one, and nothing is asked.

export type Account = { id: string; email: string | null };

export async function currentAccount(): Promise<Account | null> {
  if (!hostedMode()) return null;
  const supabase = await supabaseServer();
  const { data } = await supabase.auth.getClaims();
  const claims = data?.claims;
  if (!claims?.sub) return null;
  return { id: claims.sub, email: typeof claims.email === "string" ? claims.email : null };
}

// The account, or a 401 the screens can answer by sending the person to sign in.
export async function requireAccount(): Promise<Account> {
  const account = await currentAccount();
  if (!account) throw new ApiError(401, "SIGN_IN_REQUIRED", "Sign in to use WERA.");
  return account;
}

// What `call` needs: the account when hosted (and a 401 when nobody is signed in), nothing self-hosted.
export async function requireAccountIfHosted(): Promise<Account | null> {
  if (!hostedMode()) return null;
  return requireAccount();
}

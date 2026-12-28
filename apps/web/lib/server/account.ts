import "server-only";

import { cache } from "react";

import { supabaseServer } from "../supabase/server";
import { hostedMode } from "./env";
import { ApiError } from "./http";

// Who is asking, as the server can prove it. Hosted, that is the Supabase session, checked on every
// call: `getClaims` verifies the token's signature rather than trusting the cookie. Self-hosted there
// is one account, the local one, and nothing is asked.

// 15 Dec (M42): `emailVerified` — whether Supabase says the address is confirmed, which the agent needs
// before an address in ADMIN_EMAILS makes the account an admin; `aal` — the session's assurance level,
// "aal2" after a second factor, which admin actions need.
// 19 Dec: `studyField` is what the landing page's "What did you study?" kept on the user at sign-up. It
// comes from the token's `user_metadata`, which the person can write, so it is only ever a starting pick.
export type Account = { id: string; email: string | null; emailVerified: boolean; aal: string | null; studyField?: unknown };

// Whether an address is confirmed is asked of Supabase (`getUser`, which reads the user from the auth
// server, never from the token), not read from the token's `user_metadata`, which the person can write
// themselves. Asked once per account and address every few minutes per server process, not per request.
const CONFIRMED_TTL_MS = 10 * 60_000;
const UNCONFIRMED_TTL_MS = 60_000;
const CONFIRMED_MAX = 10_000;
const confirmed = new Map<string, { value: boolean; until: number }>();

async function emailConfirmed(supabase: Awaited<ReturnType<typeof supabaseServer>>, id: string, email: string | null): Promise<boolean> {
  if (!email) return false;
  const key = `${id}:${email.toLowerCase()}`;
  const hit = confirmed.get(key);
  if (hit && hit.until > Date.now()) return hit.value;
  const { data } = await supabase.auth.getUser();
  const user = data?.user;
  const value = !!(user && user.id === id && user.email?.toLowerCase() === email.toLowerCase() && user.email_confirmed_at);
  if (confirmed.size >= CONFIRMED_MAX) confirmed.clear();
  confirmed.set(key, { value, until: Date.now() + (value ? CONFIRMED_TTL_MS : UNCONFIRMED_TTL_MS) });
  return value;
}

// 4 Dec (M4): once per request. Every agent call asks (`requireAccountIfHosted`), so a /jobs render
// verified the same token about seven times. React's `cache` keeps one answer for one server render;
// in a route handler it is a plain call, as before.
export const currentAccount = cache(async (): Promise<Account | null> => {
  if (!hostedMode()) return null;
  const supabase = await supabaseServer();
  const { data } = await supabase.auth.getClaims();
  const claims = data?.claims;
  if (!claims?.sub) return null;
  const email = typeof claims.email === "string" ? claims.email : null;
  return {
    id: claims.sub,
    email,
    emailVerified: await emailConfirmed(supabase, claims.sub, email),
    aal: typeof claims.aal === "string" ? claims.aal : null,
    studyField: (claims.user_metadata as Record<string, unknown> | undefined)?.study_field,
  };
});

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

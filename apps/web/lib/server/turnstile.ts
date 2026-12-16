import "server-only";

// 15 Dec (M42): Cloudflare Turnstile, the bot check on "Create account" and "Email me a sign-in link". The
// widget on the sign-in page puts a token in the form (`cf-turnstile-response`), and the route checks it
// with Cloudflare before asking Supabase for anything. Off (every request allowed) when TURNSTILE_SECRET_KEY
// isn't set: dev, the demo and a self-hosted install have no keys.

const VERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify";
export const TURNSTILE_FIELD = "cf-turnstile-response";

/** The site key for the widget, or null when Turnstile is off (either key missing). Public by design. */
export function turnstileSiteKey(): string | null {
  const site = process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY?.trim();
  return site && process.env.TURNSTILE_SECRET_KEY?.trim() ? site : null;
}

/** Whether the form's token passes. True when Turnstile is off; false for a missing token, a refusal, or
 *  Cloudflare not answering within 5 s (fail closed: this guards account creation, not reading). */
export async function verifyTurnstile(token: string | null | undefined, ip?: string | null): Promise<boolean> {
  const secret = process.env.TURNSTILE_SECRET_KEY?.trim();
  if (!secret) return true;
  if (!token) return false;
  const body = new URLSearchParams({ secret, response: token });
  if (ip && ip !== "unknown") body.set("remoteip", ip);
  try {
    const res = await fetch(VERIFY, { method: "POST", body, cache: "no-store", signal: AbortSignal.timeout(5000) });
    if (!res.ok) return false;
    const data = (await res.json()) as { success?: boolean };
    return data.success === true;
  } catch {
    return false;
  }
}

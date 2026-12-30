import "server-only";

// The only module that reads secrets (SEC-04). Since Phase 2 the web app holds no provider
// keys at all: they live with the agent service. This app only needs to reach the agent,
// on loopback, with the shared token both processes get at start-up.

export function agentConfig(): { url: string; token: string | null } {
  return {
    url: (process.env.AGENT_URL?.trim() || "http://127.0.0.1:8787").replace(/\/+$/, ""),
    token: process.env.AGENT_TOKEN?.trim() || null,
  };
}

// Hosted WERA: people sign in with Supabase and the agent serves each account its own data
// (Phase 3, M2). Off by default, so a self-hosted install and the demo never ask anyone to sign in.
export function hostedMode(): boolean {
  return process.env.WERA_HOSTED?.trim().toLowerCase() === "true";
}

// The project's URL and publishable key. Both are public by design (the browser needs them), and the
// signed-in person's session is what gates access, not these values. The service-role key is never
// read here.
export function supabaseConfig(): { url: string; key: string } {
  const url = process.env.NEXT_PUBLIC_SUPABASE_URL?.trim();
  const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY?.trim();
  if (!url || !key) throw new Error("Supabase isn't configured: set NEXT_PUBLIC_SUPABASE_URL and NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY.");
  return { url, key };
}

export function supabaseCookieOptions() {
  return { httpOnly: true, secure: process.env.NODE_ENV === "production", sameSite: "lax" as const };
}

// Where the sign-in link sends people back to: this app's own address, as the browser reaches it.
export function publicUrl(): string {
  return (process.env.WERA_PUBLIC_URL?.trim() || "http://localhost:3000").replace(/\/+$/, "");
}

// A `?next=` page to send someone on to, kept on this site (1 Dec). Checking only for a leading "/" and
// no "//" let `/\evil.com` and `/<tab>/evil.com` through: a URL parser reads both as another host.
// So the path is resolved against this app's address and kept only if it stays here.
export function localPath(value: string | null | undefined, fallback: string): string {
  if (!value || !value.startsWith("/")) return fallback;
  try {
    const base = new URL(publicUrl());
    const target = new URL(value, base);
    return target.origin === base.origin ? `${target.pathname}${target.search}${target.hash}` : fallback;
  } catch {
    return fallback;
  }
}

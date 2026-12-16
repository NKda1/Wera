// 15 Dec (M42): the browser-facing security headers. Plain (no `server-only`): `next.config.ts` reads the
// static ones, and `proxy.ts` builds the Content-Security-Policy per request, with a fresh nonce.

/** Sent on every response (`next.config.ts` `headers()`), static files included. */
export const SECURITY_HEADERS: { key: string; value: string }[] = [
  // Two years, subdomains too. Browsers ignore it over plain http, so local `http://localhost` is untouched.
  { key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains" },
  // Never framed (clickjacking); the CSP's `frame-ancestors 'none'` says the same to newer browsers.
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  // Nothing WERA does needs a camera, a microphone, a location, payments or USB.
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=(), usb=(), browsing-topics=()" },
];

// Cloudflare Turnstile (the sign-up bot check): its script, and the iframe it renders the check in.
const TURNSTILE = "https://challenges.cloudflare.com";
// PostHog's EU hosts (M46): events go to `eu.i`, and its loader fetches extensions from `eu-assets`.
const POSTHOG = ["https://eu.i.posthog.com", "https://eu-assets.i.posthog.com"];

/** A fresh, unguessable nonce for one response's scripts. */
export function makeNonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return btoa(String.fromCharCode(...bytes));
}

/** The page's Content-Security-Policy. Scripts run only with this response's nonce (Next.js puts it on its
 *  own scripts, from this header; the layout's theme script and the Turnstile loader take it by hand), and
 *  `'strict-dynamic'` lets those load what they need. Styles allow inline: React writes `style=` attributes
 *  into the server HTML, which a nonce can't cover. `supabaseUrl` is where the browser could talk to
 *  Supabase (today only the server does; listed so a browser client needn't loosen this later). */
export function contentSecurityPolicy(nonce: string, opts: { dev?: boolean; https?: boolean; supabaseUrl?: string | null } = {}): string {
  const supabase = opts.supabaseUrl ? [opts.supabaseUrl, opts.supabaseUrl.replace(/^http/, "ws")] : [];
  const directives: [string, string[]][] = [
    ["default-src", ["'self'"]],
    // `'unsafe-eval'` in development only: React rebuilds server error stacks with eval there.
    ["script-src", ["'self'", `'nonce-${nonce}'`, "'strict-dynamic'", TURNSTILE, ...POSTHOG, ...(opts.dev ? ["'unsafe-eval'"] : [])]],
    ["style-src", ["'self'", "'unsafe-inline'"]],
    // `data:` for the two-step QR code Supabase hands back as an SVG data URI; `blob:` for CV previews.
    ["img-src", ["'self'", "data:", "blob:"]],
    ["font-src", ["'self'", "data:"]],
    ["connect-src", ["'self'", ...supabase, TURNSTILE, ...POSTHOG, ...(opts.dev ? ["ws:"] : [])]],
    ["frame-src", ["'self'", TURNSTILE, "blob:"]],
    ["worker-src", ["'self'", "blob:"]],
    ["object-src", ["'none'"]],
    ["base-uri", ["'self'"]],
    ["form-action", ["'self'"]],
    ["frame-ancestors", ["'none'"]],
  ];
  const policy = directives.map(([name, values]) => `${name} ${values.join(" ")}`);
  if (opts.https) policy.push("upgrade-insecure-requests");
  return policy.join("; ");
}

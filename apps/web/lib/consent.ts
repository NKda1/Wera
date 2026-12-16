// 15 Dec (M43): the cookie choice (PECR). Only the Supabase session cookie is set today, and it is strictly
// necessary, so it needs no consent. Analytics (PostHog, M46) waits for `hasAnalyticsConsent()`: until it
// is true PostHog runs cookieless (`persistence: "memory"`), and it listens for `CONSENT_EVENT` to switch.
//
// The choice is kept in a first-party cookie (readable by the server, a year) and in localStorage (in case
// cookies are cleared but storage isn't). Either holding a choice means the banner is not shown again.

export type Consent = "analytics" | "necessary";

export const CONSENT_COOKIE = "wera_consent";
export const CONSENT_EVENT = "wera:consent";
const STORAGE_KEY = "wera.consent";
const YEAR_SECONDS = 365 * 24 * 60 * 60;

/** A stored value read as a choice, or null when it isn't one. */
export function parseConsent(value: string | null | undefined): Consent | null {
  return value === "analytics" || value === "necessary" ? value : null;
}

/** The choice in a `Cookie` header (or `document.cookie`), or null. */
export function consentFromCookies(header: string | null | undefined): Consent | null {
  for (const part of (header ?? "").split(";")) {
    const [name, ...rest] = part.trim().split("=");
    if (name === CONSENT_COOKIE) return parseConsent(decodeURIComponent(rest.join("=")));
  }
  return null;
}

/** The choice this browser made, or null when it hasn't made one. Always null on the server. */
export function readConsent(): Consent | null {
  if (typeof document === "undefined") return null;
  const fromCookie = consentFromCookies(document.cookie);
  if (fromCookie) return fromCookie;
  try {
    return parseConsent(window.localStorage.getItem(STORAGE_KEY));
  } catch {
    return null;
  }
}

/** Whether analytics may set cookies and identify this browser. False until the person says yes. */
export function hasAnalyticsConsent(): boolean {
  return readConsent() === "analytics";
}

/** Keep the choice, and tell anything listening (`onConsentChange`). */
export function setConsent(choice: Consent): void {
  if (typeof document === "undefined") return;
  const secure = window.location.protocol === "https:" ? "; Secure" : "";
  document.cookie = `${CONSENT_COOKIE}=${choice}; Path=/; Max-Age=${YEAR_SECONDS}; SameSite=Lax${secure}`;
  try {
    window.localStorage.setItem(STORAGE_KEY, choice);
  } catch {
    // The cookie holds it.
  }
  window.dispatchEvent(new CustomEvent<Consent>(CONSENT_EVENT, { detail: choice }));
}

/** Call `listener` with each new choice. Returns the unsubscribe. */
export function onConsentChange(listener: (choice: Consent) => void): () => void {
  if (typeof window === "undefined") return () => {};
  const handle = (event: Event) => {
    const choice = parseConsent((event as CustomEvent<string>).detail);
    if (choice) listener(choice);
  };
  window.addEventListener(CONSENT_EVENT, handle);
  return () => window.removeEventListener(CONSENT_EVENT, handle);
}

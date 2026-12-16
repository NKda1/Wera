import { TurnstileWidget } from "./TurnstileWidget";

// Sign in, create an account, ask for a reset link, or ask for a sign-in link (5 Dec). A plain form: it
// posts to the matching route, which sets the session and redirects (no client script needed).
// 15 Dec (M42): `turnstileSiteKey` puts Cloudflare's bot check above the button (create and link only); its
// script (loaded by the page) fills a hidden `cf-turnstile-response` field the route verifies.
export function LoginForm({
  next,
  mode,
  turnstileSiteKey = null,
}: {
  next: string;
  mode: "signin" | "create" | "reset" | "link";
  turnstileSiteKey?: string | null;
}) {
  const creating = mode === "create";
  const resetting = mode === "reset";
  const linking = mode === "link";
  const action = resetting ? "/auth/reset" : linking ? "/auth/magic" : "/auth/password";
  return (
    <form action={action} method="post" className="flex flex-col gap-3">
      {resetting ? null : <input type="hidden" name="next" value={next} />}
      {resetting || linking ? null : <input type="hidden" name="intent" value={mode} />}
      <label htmlFor="email" className="text-small font-semibold">
        Email
      </label>
      <input id="email" name="email" type="email" autoComplete="email" required className="min-h-11 border border-line bg-surface px-3 text-[16px]" />
      {resetting || linking ? null : (
        <>
          <label htmlFor="password" className="text-small font-semibold">
            Password
          </label>
          <input
            id="password"
            name="password"
            type="password"
            autoComplete={creating ? "new-password" : "current-password"}
            minLength={8}
            required
            className="min-h-11 border border-line bg-surface px-3 text-[16px]"
          />
        </>
      )}
      {turnstileSiteKey ? <TurnstileWidget siteKey={turnstileSiteKey} /> : null}
      <button type="submit" className="min-h-11 bg-forest-700 px-4 font-semibold text-white">
        {creating ? "Create account" : resetting ? "Send reset link" : linking ? "Send sign-in link" : "Sign in"}
      </button>
    </form>
  );
}

// Send the confirmation link again (1 Dec): shown when sign-in was refused for an unconfirmed address,
// or after creating an account. The email isn't carried in the page's address, so it's asked for here.
export function ResendForm() {
  return (
    <form action="/auth/resend" method="post" className="flex flex-col gap-2 border border-line p-3">
      <label htmlFor="resend-email" className="text-small font-semibold">
        Email to send the confirmation link to
      </label>
      <input
        id="resend-email"
        name="email"
        type="email"
        autoComplete="email"
        required
        className="min-h-11 border border-line bg-surface px-3 text-[16px]"
      />
      <button type="submit" className="min-h-11 border border-forest-700 px-4 font-semibold text-forest-700">
        Send the link again
      </button>
    </form>
  );
}

import Link from "next/link";

import { loginHref } from "@/lib/studyFields";
import { buttonClass } from "@/lib/ui/Button";
import { Input, Label } from "@/lib/ui/Field";

import { TurnstileWidget } from "./TurnstileWidget";

// Sign in, create an account, ask for a reset link, or ask for a sign-in link (5 Dec). A plain form: it
// posts to the matching route, which sets the session and redirects (no client script needed).
// 15 Dec (M42): `turnstileSiteKey` puts Cloudflare's bot check above the button (create and link only); its
// script (loaded by the page) fills a hidden `cf-turnstile-response` field the route verifies.
// 19 Dec (launch look): the email and "What did you study?" from the landing page come in as `email` and
// `field`; the field is a hidden input, passed on to the confirmation link (`/auth/password`).
export function LoginForm({
  next,
  mode,
  turnstileSiteKey = null,
  email,
  field,
}: {
  next: string;
  mode: "signin" | "create" | "reset" | "link";
  turnstileSiteKey?: string | null;
  email?: string;
  field?: string;
}) {
  const creating = mode === "create";
  const resetting = mode === "reset";
  const linking = mode === "link";
  const action = resetting ? "/auth/reset" : linking ? "/auth/magic" : "/auth/password";
  return (
    <form action={action} method="post" className="flex flex-col gap-5">
      {resetting ? null : <input type="hidden" name="next" value={next} />}
      {resetting || linking ? null : <input type="hidden" name="intent" value={mode} />}
      {creating && field ? <input type="hidden" name="field" value={field} /> : null}
      <div>
        <Label htmlFor="email">Email</Label>
        <Input id="email" name="email" type="email" autoComplete="email" required defaultValue={email} placeholder="you@university.ac.uk" className="min-h-12" />
      </div>
      {resetting || linking ? null : (
        <div>
          <div className="flex items-baseline justify-between gap-3">
            <Label htmlFor="password">Password</Label>
            {creating ? null : (
              <Link href={loginHref("reset", { next, email })} className="mb-1.5 text-small font-semibold text-forest-700 underline underline-offset-2">
                Forgot password?
              </Link>
            )}
          </div>
          <Input
            id="password"
            name="password"
            type="password"
            autoComplete={creating ? "new-password" : "current-password"}
            minLength={8}
            required
            className="min-h-12"
          />
        </div>
      )}
      {turnstileSiteKey ? <TurnstileWidget siteKey={turnstileSiteKey} /> : null}
      <button type="submit" className={buttonClass("primary", "min-h-12 w-full")}>
        {creating ? "Create account" : resetting ? "Send reset link" : linking ? "Send sign-in link" : "Sign in"}
      </button>
    </form>
  );
}

// Send the confirmation link again (1 Dec): shown when sign-in was refused for an unconfirmed address,
// or after creating an account. The email isn't carried in the page's address, so it's asked for here.
export function ResendForm() {
  return (
    <form action="/auth/resend" method="post" className="flex flex-col gap-2 border-2 border-edge bg-mint-50 p-4">
      <Label htmlFor="resend-email" className="mb-0">
        Email to send the confirmation link to
      </Label>
      <Input id="resend-email" name="email" type="email" autoComplete="email" required />
      <button type="submit" className={buttonClass("secondary", "w-full")}>
        Send the link again
      </button>
    </form>
  );
}

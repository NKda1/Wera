import type { Metadata } from "next";
import Link from "next/link";
import { headers } from "next/headers";
import { redirect } from "next/navigation";
import Script from "next/script";

import { currentAccount } from "@/lib/server/account";
import { localPath } from "@/lib/server/env";
import { turnstileSiteKey } from "@/lib/server/turnstile";
import { LegalLinks } from "@/lib/ui/LegalLinks";

import { LoginForm, ResendForm } from "./LoginForm";

export const metadata: Metadata = { title: "Sign in" };

const MESSAGES: Record<string, string> = {
  invalid: "Enter an email address and a password of at least 8 characters.",
  signin: "That email and password don't match an account.",
  create: "Couldn't create the account. The email may already have one.",
  confirm: "Check your email to confirm the account, then sign in.",
  reset: "Couldn't send the reset link. Try again in a few minutes.",
  sent: "If an account exists for that email, a reset link is on its way. Check your inbox.",
  link: "That sign-in link has expired or was already used. Ask for a new one.",
  // Supabase's own reasons, passed on (1 Dec).
  mailer: "WERA can't send email to that address yet. The beta's email isn't fully set up.",
  ratelimit: "Too many emails were sent just now. Try again in a few minutes.",
  busy: "Too many sign-in attempts just now. Try again in a few minutes.",
  weak: "That password is too easy to guess. Try a longer one with a mix of letters, numbers and symbols.",
  exists: "That email already has an account. Sign in, or reset the password if you've forgotten it.",
  unconfirmed: "Confirm your email first. We can send the link again.",
  resend: "Couldn't send the link. Try again in a few minutes.",
  "sent-confirm": "If that email is waiting to be confirmed, a new link is on its way. Check your inbox.",
  // 5 Dec: the emailed sign-in link (/auth/magic).
  "invalid-email": "Enter a valid email address.",
  "sent-link": "If an account exists for that email, a sign-in link is on its way. It works once.",
  magic: "Couldn't send the sign-in link. Try again in a few minutes.",
  // 15 Dec (M42): the Turnstile check didn't pass (or wasn't done).
  bot: "We couldn't confirm you're not a bot. Wait for the check above the button, then try again.",
};

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string; error?: string; mode?: string }>;
}) {
  const { next, error, mode } = await searchParams;
  const safeNext = localPath(next, "/jobs");
  // Someone already signed in has nothing to do here (1 Dec). Self-hosted there is no account.
  if (await currentAccount()) redirect(safeNext);
  const creating = mode === "create";
  const resetting = mode === "reset";
  const linking = mode === "link";
  // 15 Dec (M42): the bot check goes on creating an account and on asking for a sign-in link.
  const checked = creating || linking;
  const siteKey = turnstileSiteKey();
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  const heading = creating ? "Create your WERA account" : resetting ? "Reset your password" : linking ? "Email me a sign-in link" : "Sign in to WERA";
  return (
    <main className="mx-auto flex max-w-sm flex-col gap-6 px-4 py-16">
      {/* Back to the landing page (3 Dec). */}
      <Link href="/" className="self-start text-small text-ink-2 underline">
        ← WERA
      </Link>
      <h1 className="text-[28px] font-bold tracking-[-0.02em]">{heading}</h1>
      {error && MESSAGES[error] ? (
        <p role="alert" className="text-small text-red-700">
          {MESSAGES[error]}
        </p>
      ) : null}
      {error === "unconfirmed" || error === "confirm" ? <ResendForm /> : null}
      <LoginForm
        next={safeNext}
        mode={creating ? "create" : resetting ? "reset" : linking ? "link" : "signin"}
        turnstileSiteKey={checked ? siteKey : null}
      />
      {/* 15 Dec (M42): Turnstile's loader, with this response's CSP nonce; only where the form asks for the check. */}
      {checked && siteKey ? <Script src="https://challenges.cloudflare.com/turnstile/v0/api.js" strategy="afterInteractive" nonce={nonce} /> : null}
      <p className="text-small text-ink-2">
        {creating ? (
          <Link href={`/login?next=${encodeURIComponent(safeNext)}`} className="underline">
            I already have an account
          </Link>
        ) : resetting || linking ? (
          <Link href={`/login?next=${encodeURIComponent(safeNext)}`} className="underline">
            Sign in with a password
          </Link>
        ) : (
          <>
            <Link href={`/login?mode=reset&next=${encodeURIComponent(safeNext)}`} className="underline">
              Forgot your password?
            </Link>
            {" · "}
            <Link href={`/login?mode=link&next=${encodeURIComponent(safeNext)}`} className="underline">
              Email me a sign-in link
            </Link>
            {" · "}
            <Link href={`/login?mode=create&next=${encodeURIComponent(safeNext)}`} className="underline">
              Create an account
            </Link>
          </>
        )}
      </p>
      {/* 15 Dec (M43). */}
      <LegalLinks className="border-t border-line pt-4" />
    </main>
  );
}

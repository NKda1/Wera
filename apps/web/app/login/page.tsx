import type { Metadata } from "next";
import Link from "next/link";
import { headers } from "next/headers";
import { redirect } from "next/navigation";
import Script from "next/script";

import { currentAccount } from "@/lib/server/account";
import { localPath } from "@/lib/server/env";
import { turnstileSiteKey } from "@/lib/server/turnstile";
import { loginHref, studyField } from "@/lib/studyFields";
import { DotShadow } from "@/lib/ui/DotShadow";
import { LegalLinks } from "@/lib/ui/LegalLinks";
import { Logo } from "@/lib/ui/Logo";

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

// 19 Dec (launch look, FinalSignin): what a first session looks like, beside the form.
const FIRST_SESSION: [string, string][] = [
  ["Upload your CV", "WERA reads it and shows the role families your experience fits."],
  ["See your first shortlist", "Each job gets a fit score out of 10, with the reasons and how old the ad is."],
  ["Approve and apply", "A tailored CV and cover letter for each job you approve, ready to review."],
];

const modeLink = "font-semibold text-forest-700 underline underline-offset-2";

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string; error?: string; mode?: string; email?: string; field?: string }>;
}) {
  const { next, error, mode, email, field } = await searchParams;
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
  const heading = creating ? "Create your free account" : resetting ? "Reset your password" : linking ? "Email me a sign-in link" : "Welcome back";
  const tag = creating ? "Sign up" : resetting ? "Reset" : linking ? "Sign-in link" : "Sign in";
  // 20 Dec: the mode links keep the email and study field someone arrived with (`loginHref`).
  const kept = { next: safeNext, email, field };
  const back = loginHref("signin", kept);
  return (
    <div className="flex min-h-dvh flex-col bg-mint-50 bg-dots-soft">
      <header className="border-b-2 border-edge bg-surface">
        <div className="mx-auto flex max-w-6xl items-center gap-4 px-4 py-3 sm:px-6">
          <Link href="/" className="flex min-h-11 items-center" aria-label="WERA home">
            <Logo />
          </Link>
          {/* Back to the landing page (3 Dec). */}
          <Link href="/" className="ml-auto flex min-h-11 items-center text-[15px] font-semibold text-ink underline underline-offset-2">
            ← Back to home
          </Link>
        </div>
      </header>

      <main id="main" className="mx-auto flex w-full max-w-6xl flex-1 flex-wrap items-center justify-center gap-12 px-4 py-12 sm:px-6 lg:gap-18">
        <DotShadow offset={16} className="w-full max-w-[440px] min-w-0">
          <section className="flex flex-col gap-6 border-2 border-edge bg-surface p-6 sm:p-10" aria-labelledby="login-title">
            <div>
              <p className="mb-3 inline-block border-2 border-edge bg-accent px-2 py-0.5 font-mono text-[12px] tracking-[0.06em] text-white uppercase">{tag}</p>
              <h1 id="login-title" className="text-[32px] leading-tight font-bold tracking-[-0.02em]">
                {heading}
              </h1>
            </div>
            {error && MESSAGES[error] ? (
              <p role="alert" className="border-2 border-red-700 bg-red-50 px-3 py-2 text-small font-medium text-red-700">
                {MESSAGES[error]}
              </p>
            ) : null}
            {error === "unconfirmed" || error === "confirm" ? <ResendForm /> : null}
            <LoginForm
              next={safeNext}
              mode={creating ? "create" : resetting ? "reset" : linking ? "link" : "signin"}
              turnstileSiteKey={checked ? siteKey : null}
              email={email}
              field={creating ? studyField(field)?.id : undefined}
            />
            {/* 15 Dec (M42): Turnstile's loader, with this response's CSP nonce; only where the form asks for the check. */}
            {checked && siteKey ? <Script src="https://challenges.cloudflare.com/turnstile/v0/api.js" strategy="afterInteractive" nonce={nonce} /> : null}
            {creating ? (
              <p className="text-small text-ink-2">
                By creating an account you agree to the{" "}
                <Link href="/terms" className="underline underline-offset-2">
                  Terms
                </Link>{" "}
                and the{" "}
                <Link href="/privacy" className="underline underline-offset-2">
                  Privacy notice
                </Link>
                .
              </p>
            ) : null}
            <p className="flex flex-col gap-2 text-[15px] text-ink-2">
              {creating ? (
                <Link href={back} className={modeLink}>
                  I already have an account
                </Link>
              ) : resetting || linking ? (
                <Link href={back} className={modeLink}>
                  Sign in with a password
                </Link>
              ) : (
                <>
                  <Link href={loginHref("link", kept)} className={modeLink}>
                    Email me a sign-in link
                  </Link>
                  <span>
                    New to WERA?{" "}
                    <Link href={loginHref("create", kept)} className={modeLink}>
                      Create an account
                    </Link>
                  </span>
                </>
              )}
            </p>
            {/* 15 Dec (M43). */}
            <LegalLinks className="border-t-2 border-line pt-4" />
          </section>
        </DotShadow>

        <section aria-labelledby="next-title" className="hidden max-w-[460px] min-w-0 flex-1 flex-col gap-5 border-2 border-edge bg-surface p-8 shadow-hard-xl md:flex">
          <h2 id="next-title" className="text-[26px] leading-tight font-bold tracking-[-0.02em]">
            New here? This is what your first session looks like.
          </h2>
          <ol className="flex flex-col gap-4">
            {FIRST_SESSION.map(([title, body], i) => (
              <li key={title} className="flex gap-4">
                <span
                  className={`flex size-10 shrink-0 items-center justify-center border-2 border-edge font-mono shadow-hard-sm ${i === 0 ? "bg-accent text-white" : "bg-surface text-forest-900"}`}
                >
                  {i + 1}
                </span>
                <div>
                  <h3 className="text-[18px] font-bold">{title}</h3>
                  <p className="mt-1 text-[15px] text-ink-2">{body}</p>
                </div>
              </li>
            ))}
          </ol>
        </section>
      </main>
    </div>
  );
}

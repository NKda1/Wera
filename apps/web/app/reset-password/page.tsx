import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = { title: "Choose a new password" };

const MESSAGES: Record<string, string> = {
  mismatch: "The two passwords don't match. Type the same password in both boxes.",
  short: "Use a password of at least 8 characters.",
  same: "That's the password you already have. Choose a different one.",
  weak: "That password is too easy to guess. Try a longer one with a mix of letters, numbers and symbols.",
  expired: "This reset link's sign-in has run out. Ask for a new reset link and try again.",
  update: "Couldn't save the new password. Ask for a new reset link and try again.",
};

// Reached from the emailed link, which signs the person in for this one step, and from Settings as
// "Change password" (3 Dec), so the heading fits both. The proxy sends anyone without a session to
// sign in first.
export default async function ResetPasswordPage({ searchParams }: { searchParams: Promise<{ error?: string }> }) {
  const { error } = await searchParams;
  return (
    <main className="mx-auto flex max-w-sm flex-col gap-6 px-4 py-16">
      <h1 className="text-[28px] font-bold tracking-[-0.02em]">Choose a new password</h1>
      {error && MESSAGES[error] ? (
        <p role="alert" className="text-small text-red-700">
          {MESSAGES[error]}
        </p>
      ) : null}
      <form action="/auth/update-password" method="post" className="flex flex-col gap-3">
        <label htmlFor="password" className="text-small font-semibold">
          New password
        </label>
        <input
          id="password"
          name="password"
          type="password"
          autoComplete="new-password"
          minLength={8}
          required
          className="min-h-11 border border-line bg-surface px-3 text-[16px]"
        />
        <label htmlFor="confirm" className="text-small font-semibold">
          Confirm new password
        </label>
        <input
          id="confirm"
          name="confirm"
          type="password"
          autoComplete="new-password"
          minLength={8}
          required
          className="min-h-11 border border-line bg-surface px-3 text-[16px]"
        />
        <button type="submit" className="min-h-11 bg-forest-700 px-4 font-semibold text-white">
          Save password
        </button>
      </form>
      <p className="text-small text-ink-2">
        {error === "expired" || error === "update" ? (
          <>
            <Link href="/login?mode=reset" className="underline">
              Send a new reset link
            </Link>
            {" · "}
          </>
        ) : null}
        <Link href="/login" className="underline">
          Back to sign in
        </Link>
      </p>
    </main>
  );
}

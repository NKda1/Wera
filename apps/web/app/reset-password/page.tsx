import type { Metadata } from "next";

export const metadata: Metadata = { title: "Choose a new password" };

const MESSAGES: Record<string, string> = {
  short: "Use a password of at least 8 characters.",
  update: "Couldn't save the new password. Ask for a new reset link and try again.",
};

// Reached from the emailed link, which signs the person in for this one step. The proxy sends anyone
// without that session to sign in first.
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
        <button type="submit" className="min-h-11 bg-forest-700 px-4 font-semibold text-white">
          Save password
        </button>
      </form>
    </main>
  );
}

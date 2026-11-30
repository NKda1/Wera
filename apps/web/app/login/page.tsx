import type { Metadata } from "next";
import Link from "next/link";

import { LoginForm } from "./LoginForm";

export const metadata: Metadata = { title: "Sign in" };

const MESSAGES: Record<string, string> = {
  invalid: "Enter an email address and a password of at least 8 characters.",
  signin: "That email and password don't match an account.",
  create: "Couldn't create the account. The email may already have one.",
  confirm: "Check your email to confirm the account, then sign in.",
};

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string; error?: string; mode?: string }>;
}) {
  const { next, error, mode } = await searchParams;
  const safeNext = next && next.startsWith("/") && !next.startsWith("//") ? next : "/jobs";
  const creating = mode === "create";
  return (
    <main className="mx-auto flex max-w-sm flex-col gap-6 px-4 py-16">
      <h1 className="text-[28px] font-bold tracking-[-0.02em]">{creating ? "Create your WERA account" : "Sign in to WERA"}</h1>
      {error && MESSAGES[error] ? (
        <p role="alert" className="text-small text-red-700">
          {MESSAGES[error]}
        </p>
      ) : null}
      <LoginForm next={safeNext} mode={creating ? "create" : "signin"} />
      <p className="text-small text-ink-2">
        {creating ? (
          <Link href={`/login?next=${encodeURIComponent(safeNext)}`} className="underline">
            I already have an account
          </Link>
        ) : (
          <Link href={`/login?mode=create&next=${encodeURIComponent(safeNext)}`} className="underline">
            Create an account
          </Link>
        )}
      </p>
    </main>
  );
}

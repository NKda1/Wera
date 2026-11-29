import type { Metadata } from "next";

import { LoginForm } from "./LoginForm";

export const metadata: Metadata = { title: "Sign in" };

export default async function LoginPage({ searchParams }: { searchParams: Promise<{ next?: string; error?: string }> }) {
  const { next, error } = await searchParams;
  return (
    <main className="mx-auto flex max-w-sm flex-col gap-6 px-4 py-16">
      <h1 className="text-[28px] font-bold tracking-[-0.02em]">Sign in to WERA</h1>
      <p className="text-[15px] text-ink-2">We email you a one-time link. No password.</p>
      {error ? (
        <p role="alert" className="text-small text-red-700">
          That link has expired or was already used. Ask for a new one.
        </p>
      ) : null}
      <LoginForm next={next && next.startsWith("/") && !next.startsWith("//") ? next : "/jobs"} />
    </main>
  );
}

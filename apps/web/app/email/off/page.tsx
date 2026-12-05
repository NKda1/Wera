import type { Metadata } from "next";
import Link from "next/link";

import { Logo } from "@/lib/ui/Logo";

export const metadata: Metadata = { title: "New-jobs emails" };

// Where a new-jobs email's "Turn these emails off" link lands (5 Dec), signed out. It asks first, so a
// mail scanner opening the link changes nothing; the button posts to /email/unsubscribe.
export default async function EmailOffPage({ searchParams }: { searchParams: Promise<{ a?: string; t?: string; done?: string; error?: string }> }) {
  const { a, t, done, error } = await searchParams;
  const ready = !done && !error && a && t;
  return (
    <main className="mx-auto flex max-w-sm flex-col gap-6 px-4 py-16">
      <Logo />
      <h1 className="text-[28px] font-bold tracking-[-0.02em]">{done ? "New-jobs emails are off" : "Turn off new-jobs emails?"}</h1>
      {done ? (
        <p className="text-ink-2">You won&apos;t get an email after scheduled searches any more. Your searches still run, and new jobs still appear in WERA.</p>
      ) : error || !ready ? (
        <p role="alert" className="text-small text-red-700">
          This link isn&apos;t valid any more. You can turn the emails off in Settings instead.
        </p>
      ) : (
        <>
          <p className="text-ink-2">WERA will stop emailing you after scheduled searches. Your searches keep running, and you can turn the emails back on in Settings.</p>
          <form action="/email/unsubscribe" method="post">
            <input type="hidden" name="a" value={a} />
            <input type="hidden" name="t" value={t} />
            <button type="submit" className="min-h-11 w-full bg-forest-700 px-4 font-semibold text-white">
              Turn off new-jobs emails
            </button>
          </form>
        </>
      )}
      <p className="text-small text-ink-2">
        <Link href="/settings" className="underline">
          Open Settings
        </Link>
      </p>
    </main>
  );
}

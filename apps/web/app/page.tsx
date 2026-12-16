import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";
import { FileText, Gauge, GraduationCap, ListChecks, Search } from "lucide-react";
import type { LucideIcon } from "lucide-react";

import { currentAccount } from "@/lib/server/account";
import { hostedMode } from "@/lib/server/env";
import { ButtonLink } from "@/lib/ui/Button";
import { Card } from "@/lib/ui/Card";
import { LegalLinks } from "@/lib/ui/LegalLinks";
import { Logo } from "@/lib/ui/Logo";

export const metadata: Metadata = { title: { absolute: "WERA · Find the roles your CV fits" } };

// The front door (3 Dec). Hosted, someone with no session lands here and signs in from it; signed in,
// or self-hosted (no sign-in at all), it goes straight to the shortlist as `/` always did. It sits
// outside the (shell) group, so it shows no navigation and makes no agent calls.

const STEPS: { icon: LucideIcon; title: string; body: string }[] = [
  {
    icon: Search,
    title: "Finds the jobs",
    body: "Searches job APIs, job boards and employers' own feeds for roles that match the CV you give it.",
  },
  {
    icon: Gauge,
    title: "Scores each one against your CV",
    body: "Every job gets a fit score with the reasons behind it, so you approve a shortlist rather than read hundreds of ads.",
  },
  {
    icon: FileText,
    title: "Tailors the CV and cover letter",
    body: "For each job you approve, WERA drafts a CV and cover letter written for that role. You review and edit before anything goes out.",
  },
  {
    icon: ListChecks,
    title: "Tracks your applications",
    body: "One board for where every application stands, from applied to interview to offer.",
  },
  {
    icon: GraduationCap,
    title: "Shows what to learn next",
    body: "Upskills lists the skills the jobs keep asking for that your CV doesn't show yet, so you know what is worth learning first.",
  },
];

export default async function Landing() {
  if (!hostedMode()) redirect("/jobs");
  if (await currentAccount()) redirect("/jobs");
  return (
    <div className="min-h-dvh">
      <header className="mx-auto flex max-w-5xl items-center justify-between gap-4 px-4 pt-[max(1.25rem,env(safe-area-inset-top))] pb-5 sm:px-10">
        <Logo />
        <Link
          href="/login"
          className="flex min-h-11 items-center text-small font-semibold text-ink-2 underline underline-offset-2 hover:text-forest-900"
        >
          Sign in
        </Link>
      </header>

      <main id="main" className="mx-auto flex max-w-5xl flex-col gap-14 px-4 pt-10 pb-24 sm:px-10 sm:pt-16">
        <section className="max-w-2xl">
          <h1 className="text-[34px] leading-[1.08] font-bold tracking-[-0.025em] text-forest-900 sm:text-display">
            Your CV finds the roles. You approve the shortlist. WERA drafts the pack.
          </h1>
          <p className="mt-4 text-[17px] text-ink-2">
            WERA searches for jobs across many sources, scores each one against your CV, and writes a tailored CV and cover letter for the
            ones you choose.
          </p>
          <div className="mt-7 flex flex-col gap-3 sm:flex-row">
            <ButtonLink href="/login?mode=create">Create account</ButtonLink>
            <ButtonLink href="/login" variant="secondary">
              Sign in
            </ButtonLink>
          </div>
        </section>

        <section aria-labelledby="how">
          <h2 id="how" className="text-h2">
            What WERA does
          </h2>
          <ol className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {STEPS.map(({ icon: Icon, title, body }) => (
              <li key={title}>
                <Card className="h-full p-5">
                  <Icon className="size-5 text-forest-700" aria-hidden="true" />
                  <h3 className="mt-3 font-semibold text-forest-900">{title}</h3>
                  <p className="mt-1 text-small text-ink-2">{body}</p>
                </Card>
              </li>
            ))}
          </ol>
        </section>

        <section className="flex flex-col items-start gap-4 border-t border-line pt-10 sm:flex-row sm:items-center sm:justify-between">
          <p className="text-ink-2">Start with your CV. WERA does the searching.</p>
          <ButtonLink href="/login?mode=create">Create account</ButtonLink>
        </section>
      </main>

      {/* 15 Dec (M43). */}
      <footer className="mx-auto max-w-5xl border-t border-line px-4 py-6 sm:px-10">
        <LegalLinks />
      </footer>
    </div>
  );
}

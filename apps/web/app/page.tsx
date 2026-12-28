import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";

import { currentAccount } from "@/lib/server/account";
import { hostedMode } from "@/lib/server/env";
import { STUDY_FIELDS } from "@/lib/studyFields";
import { buttonClass } from "@/lib/ui/Button";
import { LegalLinks } from "@/lib/ui/LegalLinks";
import { LogoMark } from "@/lib/ui/Logo";

import { Features } from "./_landing/Features";
import { SampleJob } from "./_landing/Sample";

export const metadata: Metadata = { title: { absolute: "WERA · Turn the CV you have into the one they're hiring for" } };

// The front door (3 Dec; redesigned 19 Dec as FinalLanding on the launch canvas). Hosted, someone with
// no session lands here; signed in, or self-hosted (no sign-in at all), it goes straight to the shortlist
// as `/` always did. It sits outside the (shell) group, so it shows no navigation and makes no agent calls.
//
// The sign-up starts in the hero: a plain GET form to /login with `mode=create`, the email and "What did
// you study?" (`field`). No script and nothing saved; /login refills the form and drops an unknown field,
// and the field rides the confirmation link into onboarding (`lib/studyFields.ts`).

// The hero is dark in both themes, so its own colours are fixed rather than themed.
const HERO = "bg-[#0f2419] text-white";
const HERO_SUB = "text-[#a9bfb1]";
// On the dark ground the ink outline and shadow would vanish: white outline, black shadow (`!` wins over
// the primitive's own, as `cn` doesn't merge classes).
const HERO_BUTTON = "min-h-12 shrink-0 border-white! shadow-[4px_4px_0_#000]! hover:shadow-[5px_5px_0_#000]! active:shadow-none!";
const field =
  "min-h-12 w-full min-w-0 border-2 border-edge bg-white px-3.5 text-[16px] text-[#0e1a14] placeholder:text-[#56665c] focus:shadow-hard-sm-accent " +
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#8fd3ab]";

const STEPS: [string, string][] = [
  ["Upload your CV", "PDF or Word. WERA reads it and finds the role families your experience points to."],
  ["Approve your matches", "Each job comes with a fit score out of 10 and the reasons behind it. Approve, snooze or reject."],
  ["Apply first", "A tailored CV and cover letter for every approved job, ready to review and send, then every application tracked on one board."],
];

export default async function Landing() {
  if (!hostedMode()) redirect("/jobs");
  if (await currentAccount()) redirect("/jobs");
  return (
    // 20 Dec: one `main` around the page's content and the footer outside it (landmarks). The skip link's
    // target, `#main`, stays the hero's body, past the header.
    <div className="min-h-dvh">
      <main>
        <div className={`relative overflow-hidden ${HERO}`}>
          <div aria-hidden="true" className="pointer-events-none absolute inset-0 bg-dots-dark mask-fade-b [--c-dot:#2c5c40]" />
          <header className="relative mx-auto flex max-w-6xl items-center gap-4 px-4 pt-[max(1.25rem,env(safe-area-inset-top))] pb-5 sm:px-10">
            <Link href="/" className="flex min-h-11 items-center gap-2.5" aria-label="WERA home">
              <LogoMark className="size-9 border-2 border-white shadow-[3px_3px_0_#000]" />
              <span className="text-[22px] font-bold tracking-[0.02em]">WERA</span>
            </Link>
            <nav aria-label="On this page" className="ml-6 hidden gap-6 text-[15px] font-semibold md:flex">
              <a href="#what" className="text-[#d4e6da] hover:text-white">
                What it does
              </a>
              <a href="#how" className="text-[#d4e6da] hover:text-white">
                How it works
              </a>
            </nav>
            <Link href="/login" className="ml-auto flex min-h-11 items-center text-[15px] font-semibold underline underline-offset-2">
              Sign in
            </Link>
          </header>

          <div id="main" tabIndex={-1} className="relative mx-auto grid outline-none max-w-6xl items-start gap-12 px-4 pt-8 pb-20 sm:px-10 sm:pt-14 lg:grid-cols-[1.1fr_1fr]">
            <section id="signup" aria-labelledby="hero-title" className="min-w-0">
              <p className="inline-block border-2 border-white bg-accent px-2.5 py-1 font-mono text-[12px] font-semibold tracking-[0.06em] uppercase">
                The job search tool for recent graduates
              </p>
              <h1 id="hero-title" className="mt-5 text-[38px] leading-[1.04] font-bold tracking-[-0.025em] sm:text-[54px]">
                Turn the CV you have into the one they&rsquo;re hiring for.
              </h1>
              <p className={`mt-5 max-w-xl text-[18px] ${HERO_SUB}`}>
                WERA matches you to the roles you genuinely fit, rewrites your CV for each one, and finds the jobs while they&rsquo;re hours old.
              </p>
              <form method="get" action="/login" aria-label="Get started" className="mt-8 flex flex-col gap-5">
                <input type="hidden" name="mode" value="create" />
                <fieldset className="min-w-0">
                  <legend className="mb-3 text-[15px] font-semibold">What did you study?</legend>
                  <div className="flex flex-wrap gap-2">
                    {STUDY_FIELDS.map((f) => (
                      <label
                        key={f.id}
                        className="flex min-h-11 cursor-pointer items-center border-2 border-white px-3.5 text-[14px] font-semibold has-[:checked]:bg-accent has-[:checked]:shadow-[3px_3px_0_#000] has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-[#8fd3ab]"
                      >
                        <input type="radio" name="field" value={f.id} className="sr-only" />
                        {f.label}
                      </label>
                    ))}
                  </div>
                </fieldset>
                <div className="flex flex-col gap-2">
                  <label htmlFor="hero-email" className="text-[15px] font-semibold">
                    Email
                  </label>
                  <div className="flex flex-col gap-3 sm:flex-row">
                    <input id="hero-email" name="email" type="email" autoComplete="email" placeholder="you@university.ac.uk" className={field} />
                    <button type="submit" className={buttonClass("primary", HERO_BUTTON)}>
                      Find my matches
                    </button>
                  </div>
                </div>
                <p className={`text-[15px] ${HERO_SUB}`}>
                  Free to start. Already have an account?{" "}
                  <Link href="/login" className="font-semibold text-white underline underline-offset-2">
                    Sign in
                  </Link>
                </p>
              </form>
            </section>
            <SampleJob />
          </div>
        </div>

        <section id="what" aria-labelledby="what-title" className="mx-auto max-w-6xl px-4 py-20 sm:px-10">
          <h2 id="what-title" className="max-w-2xl text-[32px] leading-tight font-bold tracking-[-0.02em] sm:text-[40px]">
            Four things a job board can&rsquo;t do for you.
          </h2>
          <div className="mt-10">
            <Features />
          </div>
        </section>

        <section id="how" aria-labelledby="how-title" className="border-y-2 border-edge bg-dots-soft py-16">
          {/* The dots run the full band; the text sits on solid cards. */}
          <div className="mx-auto max-w-6xl px-4 sm:px-10">
            <h2 id="how-title" className="inline-block border-2 border-edge bg-surface px-4 py-2 text-[28px] font-bold tracking-[-0.02em] shadow-hard sm:text-[34px]">
              Three steps to your first matches.
            </h2>
            <ol className="mt-10 grid gap-6 md:grid-cols-3">
              {STEPS.map(([title, body], i) => (
                <li key={title} className="flex flex-col gap-3 border-2 border-edge bg-surface p-6 shadow-hard-lg">
                  <span
                    className={`flex size-10 items-center justify-center border-2 border-edge font-mono font-bold shadow-hard-sm ${i === 0 ? "bg-accent text-white" : "bg-surface text-forest-900"}`}
                  >
                    {i + 1}
                  </span>
                  <h3 className="text-[19px] font-bold">{title}</h3>
                  <p className="text-[15px] text-ink-2">{body}</p>
                </li>
              ))}
            </ol>
            <p className="mt-10 max-w-3xl border-2 border-edge bg-surface p-4 text-[15px]">
              <strong>NB</strong> Everything WERA writes comes from your own CV. It strengthens what you have but never invents skills or experience, so you
              can stand behind every line at interview.
            </p>
          </div>
        </section>

        <section aria-labelledby="cta-title" className={`relative overflow-hidden ${HERO}`}>
          <div aria-hidden="true" className="pointer-events-none absolute inset-0 bg-dots-dark mask-fade-t [--c-dot:#2c5c40]" />
          <div className="relative mx-auto flex max-w-6xl flex-col items-start gap-6 px-4 py-20 sm:px-10">
            <h2 id="cta-title" className="text-[32px] leading-tight font-bold tracking-[-0.02em] sm:text-[44px]">
              Get in before the queue forms.
            </h2>
            <form method="get" action="/login" aria-label="Create your free account" className="flex w-full max-w-xl flex-col gap-2">
              <input type="hidden" name="mode" value="create" />
              <label htmlFor="cta-email" className="text-[15px] font-semibold">
                Email
              </label>
              <div className="flex flex-col gap-3 sm:flex-row">
                <input id="cta-email" name="email" type="email" autoComplete="email" placeholder="you@university.ac.uk" className={field} />
                <button type="submit" className={buttonClass("primary", HERO_BUTTON)}>
                  Get started free
                </button>
              </div>
            </form>
            <p className={`text-[15px] ${HERO_SUB}`}>
              Already have an account?{" "}
              <Link href="/login" className="font-semibold text-white underline underline-offset-2">
                Sign in
              </Link>
            </p>
          </div>
        </section>
      </main>
      {/* 15 Dec (M43). 20 Dec: the page's own footer, after `main`, on the closing section's ground. */}
      <footer className={HERO}>
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-2 border-t-2 border-[#16301f] px-4 py-6 text-[#d4e6da] sm:px-10 [&_a]:text-[#d4e6da]">
          <span className="font-bold text-white">WERA</span>
          <LegalLinks />
        </div>
      </footer>
    </div>
  );
}

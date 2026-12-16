import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = { title: "Sub-processors" };

// 15 Dec (M43): DRAFT, to be reviewed before launch. Every service that processes personal data for
// hosted WERA. What each receives was read from the code on 15 Dec: Serper gets `{q, gl, hl, num}`
// (`sources/serper.py`), queries built from the profile's titles and places, and the company brief's
// company name; Firecrawl gets job and board URLs to read and discovery searches
// (`sources/firecrawl_search.py`); neither gets CV text. Regions in brackets are for the user to confirm.

type Row = { name: string; purpose: string; data: string; where: string };

const ROWS: Row[] = [
  {
    name: "Supabase",
    purpose: "Database and sign-in",
    data: "Everything in your account: email, password hash, CV, profile, jobs, drafts, tracker",
    where: "EU (Ireland)",
  },
  {
    name: "Upstash",
    purpose: "Cache and usage counters",
    data: "Your account id on daily usage counters (up to 3 days); your IP address and browser for Careerjet (up to an hour); cached search results",
    where: "[EU (Ireland)]",
  },
  {
    name: "OpenRouter",
    purpose: "Routes requests to AI models",
    data: "Your CV (contact details removed by default), job adverts, your edits and notes, for scoring and drafting",
    where: "United States",
  },
  {
    name: "AI model providers, through OpenRouter",
    purpose: "Run the AI models (for example Anthropic, OpenAI, Google, Mistral)",
    data: "The same as OpenRouter, for the model each request uses",
    where: "United States and others, by model",
  },
  {
    name: "Pydantic Logfire",
    purpose: "Service telemetry and error tracking",
    data: "Request timings, errors and your account id; designed to exclude CV text, letters and contact details",
    where: "EU",
  },
  {
    name: "Resend",
    purpose: "Email",
    data: "Your email address and the content of emails you ask for (sign-in links, new-jobs emails)",
    where: "[United States]",
  },
  {
    name: "Serper",
    purpose: "Web search",
    data: "Search terms built from your target job titles and places, and company names; not your CV",
    where: "United States",
  },
  {
    name: "Firecrawl",
    purpose: "Reads job pages and searches for job boards",
    data: "The addresses of job adverts and job boards to read, and search terms; not your CV",
    where: "United States",
  },
  {
    name: "Cloudflare Turnstile",
    purpose: "Stops automated sign-ups and sign-ins",
    data: "Your IP address and browser signals when you sign up or sign in",
    where: "Global network",
  },
  {
    name: "PostHog",
    purpose: "Product analytics, only with your consent",
    data: "Which pages and features you use, linked to your account",
    where: "EU",
  },
  {
    name: "Amazon Web Services",
    purpose: "Hosting the WERA web app and agent",
    data: "Everything WERA processes passes through it in transit; backups",
    where: "[EU (Ireland) or UK (London)]",
  },
];

export default function SubprocessorsPage() {
  return (
    <>
      <h1>Sub-processors</h1>
      <p className="text-small text-ink-2">Last updated 15 December 2026</p>
      <p>
        These are the service providers that process personal data for WERA, what each one receives and where. Each is bound by a contract
        that limits what it may do with the data. See the <Link href="/privacy">privacy notice</Link> for how WERA uses your data and how
        transfers outside the UK are protected. We will update this page before we add a new sub-processor.
      </p>

      {/* A table from 640 px; a list of cards below it, so nothing scrolls sideways on a phone. */}
      <div className="mt-6 hidden overflow-hidden rounded-card border border-line sm:block">
        <table className="w-full border-collapse text-left text-small">
          <thead className="bg-mint-50 text-forest-900">
            <tr>
              <th scope="col" className="px-3 py-2.5 font-semibold">Provider</th>
              <th scope="col" className="px-3 py-2.5 font-semibold">What for</th>
              <th scope="col" className="px-3 py-2.5 font-semibold">What it receives</th>
              <th scope="col" className="px-3 py-2.5 font-semibold">Where</th>
            </tr>
          </thead>
          <tbody>
            {ROWS.map((row) => (
              <tr key={row.name} className="border-t border-line align-top">
                <th scope="row" className="px-3 py-2.5 font-semibold text-ink">{row.name}</th>
                <td className="px-3 py-2.5">{row.purpose}</td>
                <td className="px-3 py-2.5">{row.data}</td>
                <td className="px-3 py-2.5 whitespace-nowrap">{row.where}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ul className="mt-6 !list-none !pl-0 sm:hidden">
        {ROWS.map((row) => (
          <li key={row.name} className="rounded-card border border-line p-4">
            <p className="!mt-0 font-semibold text-forest-900">{row.name}</p>
            <p className="!mt-1 text-small">{row.purpose}</p>
            <p className="!mt-1 text-small text-ink-2">{row.data}</p>
            <p className="!mt-1 text-small text-ink-2">{row.where}</p>
          </li>
        ))}
      </ul>

      <h2 id="job-sources">Job sources</h2>
      <p>
        To find jobs, WERA asks job boards and job APIs (such as Reed, Adzuna, Careerjet, Himalayas, Jooble, Arbeitnow, USAJOBS and
        ReliefWeb) and employers&apos; own job pages. They receive search terms built from your target titles and places, never your CV or
        contact details. Careerjet&apos;s terms also require the IP address and browser type of the person searching, so it receives
        yours. These sources act as independent organisations, under their own privacy policies.
      </p>
    </>
  );
}

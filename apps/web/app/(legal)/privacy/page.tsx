import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = { title: "Privacy notice" };

// 15 Dec (M43): DRAFT, to be reviewed before launch. A UK GDPR privacy notice for a UK sole trader or
// start-up running hosted WERA. The bracketed placeholders are for the user to fill in, and the legal
// review checklist is in docs/wiki/Privacy-and-data.md. Keep it in step with /subprocessors and with
// what the code does: `services/erase.py` (delete and export), `db/backup.py` (14 days).
export default function PrivacyPage() {
  return (
    <>
      <h1>Privacy notice</h1>
      <p className="text-small text-ink-2">Last updated 15 December 2026</p>

      <p>
        This notice explains what personal data WERA collects when you use it, why, who it is shared with, how long it is kept and what
        your rights are. WERA is a job-search assistant: it reads your CV, finds jobs, scores them against your CV and drafts tailored CVs
        and cover letters for the jobs you choose.
      </p>

      <h2 id="who">Who we are</h2>
      <p>
        WERA is run by [Company name or your name, trading as WERA], [registered address], [company number, if a company]. We are the
        controller of your personal data for the purposes of the UK General Data Protection Regulation (UK GDPR) and the Data Protection
        Act 2018. Our ICO registration number is [ICO registration number].
      </p>
      <p>
        Contact us about anything in this notice at <a href="mailto:[contact email]">[contact email]</a>.
      </p>

      <h2 id="what">What we collect</h2>
      <h3>Your account</h3>
      <ul>
        <li>Your email address, your password (stored by our authentication provider as a one-way hash, never in plain text), whether your email is confirmed, and when the account was created.</li>
        <li>If you turn on two-factor authentication, the factor you enrolled.</li>
      </ul>
      <h3>Your CV and profile</h3>
      <ul>
        <li>The CV you upload or paste, and every version you save. A CV usually holds your work history, education, skills and achievements.</li>
        <li>Your contact details (email, phone, address), which are kept apart from the CV.</li>
        <li>Your search profile and job preferences: the titles, places, seniority, pay and industries you are looking for.</li>
        <li>Your master cover letter, if you save one.</li>
      </ul>
      <p>
        Please leave out of your CV anything you would not want processed, such as your date of birth, health information, or a photo.
        WERA does not need them.
      </p>
      <h3>Jobs and applications</h3>
      <ul>
        <li>The jobs WERA finds or you import, their fit scores and the reasons for them, and your decisions (approve, snooze, reject, with any reason you give).</li>
        <li>The tailored CVs, cover letters, ATS reports and answers WERA drafts, and your edits to them.</li>
        <li>Your application tracker: statuses, dates, interview times and notes.</li>
        <li>Skills analysis (Upskills): the skills the jobs ask for that your CV doesn&apos;t show.</li>
      </ul>
      <h3>Usage and technical data</h3>
      <ul>
        <li>
          A record of each AI model call made for you: the task, the model, the number of tokens, the cost and how long it took. This record
          never includes the text sent or received.
        </li>
        <li>Your searches: when they ran, how many jobs they found, and what they cost.</li>
        <li>
          Service telemetry: request timings, errors and your account id, used to keep WERA working. It is designed to leave out CV text,
          letters and contact details.
        </li>
        <li>
          When you start a search, your IP address and browser type are passed to the job source Careerjet, whose terms require them. They
          are held for at most an hour to do this.
        </li>
        <li>Security signals when you sign in or sign up, through Cloudflare Turnstile, to stop automated abuse.</li>
        <li>With your permission only: analytics about which parts of WERA are used (see Cookies below).</li>
      </ul>

      <h2 id="ai">How AI is used</h2>
      <p>
        <strong>WERA uses AI models to process your CV and the job adverts.</strong> They read your CV to suggest a search profile, score
        how well each job fits it, explain the score, and write tailored CVs and cover letters. These requests go through OpenRouter, which
        passes them to the company hosting the model (for example Anthropic, OpenAI, Google or Mistral). By default your contact details are
        removed before anything is sent to a model; you can change this in Settings.
      </p>
      <p>
        Fit scores rank jobs for you, and you decide what to do with each one. WERA makes no decision about you that has a legal or similarly
        significant effect, and nothing is sent to an employer unless you send it yourself.
      </p>
      <p>
        We do not use your data to train AI models, and we choose providers whose terms say they don&apos;t train on it either. [Confirm
        against each provider&apos;s current terms and OpenRouter&apos;s data policy settings before launch.]
      </p>

      <h2 id="why">Why we use it, and our lawful bases</h2>
      <ul>
        <li>
          <strong>To provide WERA to you</strong> (performance of a contract, UK GDPR article 6(1)(b)): your account, CV, profile, jobs,
          scores, drafts, tracker and the emails you ask for.
        </li>
        <li>
          <strong>To keep WERA secure, working and affordable</strong> (our legitimate interests, article 6(1)(f)): sign-in protection,
          rate limits, error telemetry, spending limits per account, and backups. We have weighed these against your interests; they use
          the minimum data needed.
        </li>
        <li>
          <strong>Analytics</strong> (your consent, article 6(1)(a), and regulation 6 of the Privacy and Electronic Communications
          Regulations): only if you allow analytics cookies. You can withdraw consent at any time.
        </li>
        <li>
          <strong>To meet legal obligations</strong> (article 6(1)(c)), such as keeping records we are required to keep or answering a
          lawful request.
        </li>
      </ul>

      <h2 id="sharing">Who we share it with</h2>
      <p>
        We do not sell your data or share it for advertising. We use service providers (sub-processors) to run WERA, each under a contract
        that limits what they may do with it. The full list, with what each one receives and where, is on the{" "}
        <Link href="/subprocessors">sub-processors page</Link>. In short: our database and sign-in (Supabase), cache (Upstash), AI models
        (OpenRouter and the model hosts), telemetry (Pydantic Logfire), email (Resend), web search (Serper and Firecrawl, which receive
        search terms and job addresses, not your CV), sign-up protection (Cloudflare Turnstile), analytics with your consent (PostHog) and
        hosting (Amazon Web Services).
      </p>
      <p>
        Job sources (job boards and job APIs such as Reed, Adzuna and Careerjet) receive the search terms WERA builds from your target
        titles and places. They do not receive your CV or contact details. Careerjet also receives your IP address and browser type, as
        above.
      </p>

      <h2 id="transfers">International transfers</h2>
      <p>
        Our database is in the European Union (Ireland) and our telemetry in the EU. Some providers, including OpenRouter, the model hosts,
        Resend, Serper and Firecrawl, process data in the United States. Where data leaves the UK, we rely on the UK&apos;s adequacy
        regulations (for the EU, and for US companies certified to the UK Extension to the EU-US Data Privacy Framework) or on the
        International Data Transfer Addendum to the EU Standard Contractual Clauses. [Confirm the mechanism for each provider before
        launch.] Ask us for a copy of the safeguards.
      </p>

      <h2 id="retention">How long we keep it</h2>
      <ul>
        <li>Your account, CV, profile, jobs, drafts and tracker: until you delete your account, or until you delete them yourself.</li>
        <li>
          Database backups: 14 days. A deleted account disappears from WERA at once, and from the last backup that held it within 14
          days.
        </li>
        <li>Cached search data and usage counters: up to 3 days. Your IP address for Careerjet: up to an hour.</li>
        <li>Service telemetry: [30] days with Pydantic Logfire. [Confirm, along with any archive of it.]</li>
        <li>Emails we send: kept by Resend for [30] days for delivery records.</li>
        <li>Accounts left unused: [we may delete an account after 24 months without a sign-in, after emailing you first].</li>
      </ul>

      <h2 id="rights">Your rights</h2>
      <p>Under UK data protection law you have the right to:</p>
      <ul>
        <li><strong>access</strong> your personal data, and receive a copy;</li>
        <li><strong>have it corrected</strong> if it is wrong;</li>
        <li><strong>have it erased</strong>;</li>
        <li><strong>restrict</strong> or <strong>object to</strong> how we use it, including anything based on our legitimate interests;</li>
        <li><strong>data portability</strong>: to receive it in a machine-readable form;</li>
        <li><strong>withdraw consent</strong> where we rely on it, without affecting what was done before.</li>
      </ul>
      <p>
        You can do the most common of these yourself, at any time, in <strong>Settings</strong>: <strong>Download my data</strong> gives you
        a file of everything WERA holds about your account, and <strong>Delete my account</strong> deletes your account and its data
        immediately, including your sign-in. You can edit your CV, profile and drafts directly. For anything else, email{" "}
        <a href="mailto:[contact email]">[contact email]</a>. We will answer within one month, and we may ask you to confirm your identity.
      </p>

      <h2 id="cookies">Cookies</h2>
      <p>WERA sets as few cookies as it can.</p>
      <ul>
        <li>
          <strong>Sign-in cookies</strong> (names starting <code>sb-</code>): keep you signed in. Strictly necessary; they last as long as
          your session.
        </li>
        <li>
          <strong>Your cookie choice</strong> (<code>wera_consent</code>): remembers whether you allowed analytics, so we don&apos;t ask
          again. Strictly necessary; one year.
        </li>
        <li>
          <strong>Analytics</strong> (PostHog, names starting <code>ph_</code>): set only if you choose &ldquo;Allow analytics&rdquo;. Without
          your permission analytics, if it runs at all, sets no cookie and keeps nothing on your device.
        </li>
      </ul>
      <p>
        Your browser&apos;s local storage also keeps display preferences, such as light or dark mode. To change your cookie choice, clear
        this site&apos;s cookies and you will be asked again, or use the cookie setting in Settings.
      </p>

      <h2 id="security">Security</h2>
      <p>
        Data is encrypted in transit and at rest. Access to each account&apos;s data is limited to that account by the application and by
        database row-level security. Administrative access needs two-factor authentication and is logged.
      </p>

      <h2 id="age">Age</h2>
      <p>WERA is for people aged 16 and over.</p>

      <h2 id="complaints">Complaints</h2>
      <p>
        If you are unhappy with how we have used your data, please contact us first at <a href="mailto:[contact email]">[contact email]</a>.
        You also have the right to complain to the Information Commissioner&apos;s Office (ICO):{" "}
        <a href="https://ico.org.uk/make-a-complaint/">ico.org.uk/make-a-complaint</a>, or 0303 123 1113.
      </p>

      <h2 id="changes">Changes to this notice</h2>
      <p>If we change this notice in a way that matters, we will tell you by email or in WERA before the change takes effect.</p>
    </>
  );
}

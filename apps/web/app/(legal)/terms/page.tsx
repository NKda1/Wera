import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = { title: "Terms of use" };

// 15 Dec (M43): DRAFT, to be reviewed before launch. Terms for the free beta. Placeholders in brackets;
// the checklist is in docs/wiki/Privacy-and-data.md.
export default function TermsPage() {
  return (
    <>
      <h1>Terms of use</h1>
      <p className="text-small text-ink-2">Last updated 15 December 2026</p>

      <p>
        These terms are an agreement between you and [Company name or your name, trading as WERA] (&ldquo;we&rdquo;, &ldquo;us&rdquo;) for
        your use of WERA. By creating an account you accept them. If you don&apos;t accept them, please don&apos;t use WERA.
      </p>

      <h2 id="beta">WERA is a free beta</h2>
      <ul>
        <li>WERA is free during the beta. We will tell you in advance, by email or in WERA, before anything you use starts to cost money.</li>
        <li>
          It is a beta: features may change, break or be withdrawn, and there may be daily limits on searches and AI use per account. We
          may pause or end the beta, and will give you notice where we can so that you can download your data.
        </li>
        <li>WERA is provided &ldquo;as is&rdquo;. We don&apos;t promise it will always be available, error-free, or suitable for your needs.</li>
      </ul>

      <h2 id="no-guarantee">No guarantee of results</h2>
      <p>
        WERA helps you search and apply. It does not guarantee you an interview or a job. Job adverts come from third parties: they may be
        out of date, closed, inaccurate, or not what they seem, and we don&apos;t check or endorse any employer. Fit scores, skills analysis
        and drafts are produced by software and AI models and can be wrong.
      </p>

      <h2 id="your-applications">Your applications are yours</h2>
      <ul>
        <li>
          You are responsible for everything you send to an employer, including any CV, cover letter or answer WERA drafted. Read and check
          each one before you use it.
        </li>
        <li>
          Make sure what you send is true. Don&apos;t let a draft claim experience, qualifications or skills you don&apos;t have.
        </li>
        <li>WERA never applies to a job for you or contacts an employer on your behalf.</li>
      </ul>

      <h2 id="your-content">Your content</h2>
      <p>
        You keep all rights in your CV, letters and anything else you add. You give us permission to store and process it only to provide
        WERA to you, as described in the <Link href="/privacy">privacy notice</Link>. You can download it or delete it at any time from
        Settings.
      </p>

      <h2 id="acceptable-use">Acceptable use</h2>
      <p>You agree not to:</p>
      <ul>
        <li>use WERA for anyone but yourself, or upload another person&apos;s CV or personal data without their permission;</li>
        <li>share your account, or create accounts to get round limits;</li>
        <li>use WERA to send spam, to mass-apply to jobs you aren&apos;t interested in, or to mislead employers;</li>
        <li>upload anything unlawful, harmful, or that infringes someone else&apos;s rights;</li>
        <li>try to break, overload, scrape or reverse-engineer WERA, get round its security or limits, or reach another account&apos;s data;</li>
        <li>use WERA&apos;s output to build a competing service, or resell it.</li>
      </ul>
      <p>We may suspend or close an account that breaks these terms. Where it is fair to, we will tell you why first.</p>

      <h2 id="ending">Ending your account</h2>
      <p>
        You can delete your account at any time from Settings. This deletes your data, as the <Link href="/privacy#retention">privacy
        notice</Link> explains.
      </p>

      <h2 id="liability">Our liability</h2>
      <p>
        Nothing in these terms limits liability that can&apos;t be limited by law, including for death or personal injury caused by
        negligence, or for fraud. Otherwise, because WERA is free, we are not liable for indirect or consequential loss, or for lost
        opportunities, earnings or job offers, and our total liability to you is limited to [£100]. If you use WERA as a consumer, you also
        have rights under UK consumer law that these terms do not affect.
      </p>

      <h2 id="changes">Changes</h2>
      <p>
        We may update these terms. If a change matters, we will tell you at least [14] days before it applies. If you keep using WERA after
        that, the new terms apply; if you don&apos;t accept them, you can delete your account.
      </p>

      <h2 id="law">Law</h2>
      <p>
        These terms are governed by the law of England and Wales, and the courts of England and Wales have jurisdiction. If you live in
        Scotland or Northern Ireland, you can also bring proceedings there.
      </p>

      <h2 id="contact">Contact</h2>
      <p>
        <a href="mailto:[contact email]">[contact email]</a>
      </p>
    </>
  );
}

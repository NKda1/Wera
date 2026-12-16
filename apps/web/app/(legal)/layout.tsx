import Link from "next/link";

import { LegalLinks } from "@/lib/ui/LegalLinks";
import { Logo } from "@/lib/ui/Logo";

// 15 Dec (M43): the privacy notice, the terms and the sub-processors. Public (`proxy.ts`), outside the
// (shell) group: no navigation, no agent calls, readable signed out. The text is a draft for a legal
// review before launch (docs/wiki/Privacy-and-data.md has the checklist); it says so nowhere on the page.
export default function LegalLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="min-h-dvh">
      <header className="mx-auto flex max-w-3xl items-center justify-between gap-4 px-4 pt-[max(1.25rem,env(safe-area-inset-top))] pb-5 sm:px-8">
        <Link href="/" aria-label="WERA home">
          <Logo />
        </Link>
        <LegalLinks />
      </header>
      <main
        id="main"
        className="mx-auto max-w-3xl px-4 pt-6 pb-20 text-[16px] leading-relaxed sm:px-8 [&_a]:text-forest-700 [&_a]:underline [&_a]:underline-offset-2 [&_h1]:text-[30px] [&_h1]:leading-tight [&_h1]:font-bold [&_h1]:tracking-[-0.02em] [&_h1]:text-forest-900 [&_h2]:mt-10 [&_h2]:text-h2 [&_h2]:text-forest-900 [&_h3]:mt-6 [&_h3]:font-semibold [&_h3]:text-forest-900 [&_li]:mt-1.5 [&_p]:mt-3 [&_ul]:mt-3 [&_ul]:list-disc [&_ul]:pl-5"
      >
        {children}
      </main>
    </div>
  );
}

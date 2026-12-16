import Link from "next/link";

import { cn } from "./cn";

// 15 Dec (M43): the legal pages, linked from the landing page, sign-in and Settings. Public routes
// (`proxy.ts` lets them through signed out).
export const LEGAL_PAGES = [
  { href: "/privacy", label: "Privacy" },
  { href: "/terms", label: "Terms" },
  { href: "/subprocessors", label: "Sub-processors" },
] as const;

export function LegalLinks({ className }: { className?: string }) {
  return (
    <nav aria-label="Legal" className={cn("flex flex-wrap gap-x-4 gap-y-1 text-small text-ink-2", className)}>
      {LEGAL_PAGES.map(({ href, label }) => (
        <Link key={href} href={href} className="underline underline-offset-2 hover:text-forest-900">
          {label}
        </Link>
      ))}
    </nav>
  );
}

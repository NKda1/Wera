import type { Metadata, Viewport } from "next";
import { Instrument_Sans, JetBrains_Mono } from "next/font/google";
import { headers } from "next/headers";
import { posthogSettings } from "@/lib/server/analytics";
import { hostedMode } from "@/lib/server/env";
import { Analytics } from "@/lib/ui/Analytics";
import { CookieBanner } from "@/lib/ui/CookieBanner";
import { THEME_SCRIPT } from "@/lib/ui/ThemeToggle";
import { ToastProvider } from "@/lib/ui/Toast";
import "./globals.css";

const instrument = Instrument_Sans({ subsets: ["latin"], variable: "--font-instrument", display: "swap" });
const jetbrains = JetBrains_Mono({ subsets: ["latin"], variable: "--font-jetbrains", display: "swap" });

export const metadata: Metadata = {
  title: { default: "WERA", template: "%s · WERA" },
  description: "Your master CV finds the roles, you approve the shortlist, WERA drafts the pack.",
};

export const viewport: Viewport = {
  // Next's defaults, plus `cover`: the page runs under an iPhone's rounded corners and home
  // indicator, and the bars pinned to the bottom (toasts, save bars) pad by `safe-area-inset-*`.
  // Zoom stays allowed.
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#ffffff" },
    { media: "(prefers-color-scheme: dark)", color: "#131a16" },
  ],
};

// Every screen reads live demo state; nothing is prerendered.
export const dynamic = "force-dynamic";

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  // 15 Dec (M42): this response's CSP nonce (`proxy.ts`), for the one inline script Next.js doesn't add.
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  // 15 Dec (M46): PostHog, hosted and with a project key only; cookieless until consent (`lib/analytics.ts`).
  const posthog = posthogSettings();
  return (
    // `suppressHydrationWarning`: the theme script sets `class="dark"` before React hydrates.
    <html lang="en-GB" className={`${instrument.variable} ${jetbrains.variable}`} suppressHydrationWarning>
      <head>
        {/* Before first paint, so a dark page never flashes light. */}
        <script nonce={nonce} dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body>
        <ToastProvider>
          {children}
          {/* 15 Dec (M43): the cookie choice, hosted only (self-hosted WERA sets no analytics cookie). */}
          {hostedMode() ? <CookieBanner /> : null}
          {posthog ? <Analytics apiKey={posthog.key} host={posthog.host} /> : null}
        </ToastProvider>
      </body>
    </html>
  );
}

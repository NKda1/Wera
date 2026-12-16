"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { readConsent, setConsent, type Consent } from "../consent";
import { Button } from "./Button";

/** 15 Dec (M43): asked once, before any analytics cookie is set (PECR). Hosted only (the root layout
 *  renders it). Nothing is shown until the browser has been read, so a choice already made never flashes. */
export function CookieBanner() {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    setOpen(readConsent() === null);
  }, []);

  if (!open) return null;
  const choose = (choice: Consent) => {
    setConsent(choice);
    setOpen(false);
  };
  return (
    <section
      aria-label="Cookies"
      className="fixed inset-x-0 bottom-0 z-50 border-t border-line bg-surface px-4 pt-4 pb-[max(1rem,env(safe-area-inset-bottom))] shadow-pop sm:inset-x-auto sm:right-4 sm:bottom-4 sm:max-w-md sm:rounded-card sm:border"
    >
      <p className="text-small text-ink">
        WERA uses one cookie to keep you signed in. With your permission it would also use analytics cookies to see which parts of WERA
        people use. Nothing is shared for advertising.{" "}
        <Link href="/privacy#cookies" className="underline underline-offset-2">
          Cookies in the privacy notice
        </Link>
      </p>
      <div className="mt-3 flex flex-wrap justify-end gap-2">
        <Button variant="secondary" onClick={() => choose("necessary")}>
          Only necessary
        </Button>
        <Button onClick={() => choose("analytics")}>Allow analytics</Button>
      </div>
    </section>
  );
}

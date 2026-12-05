"use client";

import { useEffect, useRef } from "react";
import { useToast } from "./Toast";

// A server redirect can't raise a toast, so it says what happened in `?notice=` and the page it lands
// on shows it here (3 Dec): `/auth/update-password` sends `/jobs?notice=password`. The parameter is
// then taken out of the address, so a reload or a shared link doesn't say it again.

// 5 Dec: the sign-in email change (`/auth/email`, and the emailed link back to /settings).
type Notice = { message: string; tone: "ok" | "attention" | "error" };
const ok = (message: string): Notice => ({ message, tone: "ok" });
const error = (message: string): Notice => ({ message, tone: "error" });

const NOTICES: Record<string, Notice> = {
  password: ok("Password changed. Use the new one next time you sign in."),
  "email-sent": ok("Check your inbox. The change is made once you confirm it from the link we sent."),
  "email-changed": ok("Email change confirmed. If a link went to your other address too, use that one as well to finish."),
  "email-same": { message: "That's already your sign-in email.", tone: "attention" },
  "email-invalid": error("Enter a valid email address."),
  "email-taken": error("That email already has a WERA account."),
  "email-ratelimit": error("Too many emails were sent just now. Try again in a few minutes."),
  "email-signin": error("Your sign-in has run out. Sign in again, then change the email."),
  "email-failed": error("Couldn't change the email. Try again in a few minutes."),
};

export function NoticeToast({ notice }: { notice?: string }) {
  const toast = useToast();
  const shown = useRef(false);
  useEffect(() => {
    const found = notice ? NOTICES[notice] : undefined;
    if (!found || shown.current) return;
    shown.current = true;
    toast(found);
    const url = new URL(window.location.href);
    url.searchParams.delete("notice");
    window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
  }, [notice, toast]);
  return null;
}

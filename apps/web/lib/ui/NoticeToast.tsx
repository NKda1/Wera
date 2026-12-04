"use client";

import { useEffect, useRef } from "react";
import { useToast } from "./Toast";

// A server redirect can't raise a toast, so it says what happened in `?notice=` and the page it lands
// on shows it here (3 Dec): `/auth/update-password` sends `/jobs?notice=password`. The parameter is
// then taken out of the address, so a reload or a shared link doesn't say it again.

const NOTICES: Record<string, string> = {
  password: "Password changed. Use the new one next time you sign in.",
};

export function NoticeToast({ notice }: { notice?: string }) {
  const toast = useToast();
  const shown = useRef(false);
  useEffect(() => {
    const message = notice ? NOTICES[notice] : undefined;
    if (!message || shown.current) return;
    shown.current = true;
    toast({ tone: "ok", message });
    const url = new URL(window.location.href);
    url.searchParams.delete("notice");
    window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
  }, [notice, toast]);
  return null;
}

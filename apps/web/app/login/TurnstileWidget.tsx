"use client";

import { useEffect, useRef } from "react";

type Turnstile = { render: (el: HTMLElement, opts: { sitekey: string; theme?: string }) => string };

/** 15 Dec (M42): Cloudflare Turnstile's box. On a first load its script renders every `.cf-turnstile` it finds;
 *  after a client-side switch between the sign-in modes the script is already there and finds nothing new, so
 *  the box renders itself. Either way the script adds the `cf-turnstile-response` field to the form. */
export function TurnstileWidget({ siteKey }: { siteKey: string }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const turnstile = (window as unknown as { turnstile?: Turnstile }).turnstile;
    if (turnstile && box.current && !box.current.hasChildNodes()) turnstile.render(box.current, { sitekey: siteKey, theme: "auto" });
  }, [siteKey]);
  return <div ref={box} className="cf-turnstile min-h-[65px]" data-sitekey={siteKey} data-theme="auto" />;
}

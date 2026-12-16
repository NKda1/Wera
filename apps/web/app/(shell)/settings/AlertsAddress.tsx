"use client";

import { useState } from "react";
import { Button } from "@/lib/ui/Button";
import { useToast } from "@/lib/ui/Toast";

/**
 * 15 Dec (M44): this account's own job-alert address on the shared mailbox (`alerts+<tag>@domain`).
 * The scheduled inbox check routes each alert by that tag, so only the alerts sent to this address
 * become this account's jobs.
 */
export function AlertsAddress({ address }: { address: string }) {
  const toast = useToast();
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(address);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      toast({ tone: "error", message: "Your browser blocked the clipboard. Select the address and copy it." });
    }
  };

  return (
    <div className="mt-4 rounded-none border border-line px-4 py-3">
      <p className="text-[14px] font-semibold" id="alerts-address-label">
        Your alerts address
      </p>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <code className="min-w-0 flex-1 font-mono text-mono font-semibold break-all select-all">
          {address}
        </code>
        <Button variant="secondary" onClick={copy}>
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      <ol className="mt-3 list-decimal space-y-1 pl-5 text-small text-ink-2">
        <li>In LinkedIn, Indeed or another job site, open your job-alert settings.</li>
        <li>Set this address as the email your alerts go to, or forward your alert emails to it.</li>
        <li>WERA checks it every three hours once daily intake is on. Only alerts sent to this address are yours.</li>
      </ol>
      <p className="mt-2 text-small text-ink-2">
        Keep it to yourself: anyone with this address can send alerts into your jobs. If a site sends a confirmation email to it, ask your WERA admin for the link.
      </p>
    </div>
  );
}

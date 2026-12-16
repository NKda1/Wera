"use client";

import { useEffect, useState } from "react";

import { readConsent, setConsent, type Consent } from "@/lib/consent";
import { Button, buttonClass } from "@/lib/ui/Button";
import { Card, CardHeader } from "@/lib/ui/Card";
import { Dialog } from "@/lib/ui/Dialog";
import { FieldError, Input, Label } from "@/lib/ui/Field";
import { LegalLinks } from "@/lib/ui/LegalLinks";

// What the person types to delete their account (`schemas/account.py`, CONFIRM_DELETE).
const CONFIRM = "DELETE";

/** 15 Dec (M43): the person's own data. "Download my data" is a plain download of the agent's zip; "Delete
 *  my account" (hosted only: self-hosted WERA has one account, which the agent refuses to erase) asks for
 *  the word typed, then deletes the account, its data and its sign-in, and leaves for the landing page. */
export function YourDataCard({ hosted }: { hosted: boolean }) {
  const [asking, setAsking] = useState(false);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [consent, setChoice] = useState<Consent | null>(null);

  useEffect(() => setChoice(readConsent()), []);

  const close = () => {
    setAsking(false);
    setTyped("");
    setError(undefined);
  };

  const erase = async () => {
    setBusy(true);
    setError(undefined);
    try {
      const res = await fetch("/api/account", {
        method: "DELETE",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ confirm: typed.trim() }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => null);
        setError(data?.error?.message ?? "Couldn't delete the account. Try again, or email us.");
        setBusy(false);
        return;
      }
      // Signed out by the response; a full load, so nothing of the account stays in memory.
      window.location.assign("/");
    } catch {
      setError("Couldn't reach WERA. Check your connection and try again.");
      setBusy(false);
    }
  };

  return (
    <Card className="p-5 sm:p-6" aria-labelledby="your-data-title">
      <CardHeader id="your-data-title" title="Your data" description="Everything WERA keeps for you, to download or delete." />
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <a href="/api/account/export" download className={buttonClass("secondary")}>
          Download my data
        </a>
        {hosted ? (
          <Button variant="danger" onClick={() => setAsking(true)}>
            Delete my account
          </Button>
        ) : null}
      </div>
      <p className="mt-2 text-small text-ink-2">
        The download is a zip of JSON files: your CVs, letters, jobs, scores, packs, tracker and settings.
      </p>
      {hosted ? (
        <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-line pt-4">
          <p className="text-small text-ink-2">
            Analytics cookies: <span className="font-semibold text-ink">{consent === "analytics" ? "allowed" : "not allowed"}</span>
          </p>
          <Button
            variant="ghost"
            onClick={() => {
              const next: Consent = consent === "analytics" ? "necessary" : "analytics";
              setConsent(next);
              setChoice(next);
            }}
          >
            {consent === "analytics" ? "Turn analytics off" : "Allow analytics"}
          </Button>
        </div>
      ) : null}
      <LegalLinks className="mt-5 border-t border-line pt-4" />

      <Dialog
        open={asking}
        onClose={close}
        size="sm"
        title="Delete your account?"
        description="This deletes your account, your CVs, letters, jobs, packs and tracker, and your sign-in, straight away. It can't be undone. Backups that hold it are gone within 14 days."
        footer={
          <>
            <Button variant="secondary" onClick={close}>
              Keep my account
            </Button>
            <Button variant="danger" onClick={erase} busy={busy} disabled={typed.trim() !== CONFIRM}>
              Delete my account
            </Button>
          </>
        }
      >
        <div>
          <Label htmlFor="confirm-delete">
            Type <span className="font-mono">{CONFIRM}</span> to confirm
          </Label>
          <Input
            id="confirm-delete"
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            autoComplete="off"
            spellCheck={false}
            invalid={!!error}
            aria-describedby={error ? "confirm-delete-error" : undefined}
          />
          <FieldError id="confirm-delete-error">{error}</FieldError>
        </div>
      </Dialog>
    </Card>
  );
}

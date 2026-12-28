"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { Button } from "@/lib/ui/Button";
import { Card, CardHeader } from "@/lib/ui/Card";
import { FieldError, Input, Label } from "@/lib/ui/Field";

type Factor = { id: string; status: string; friendlyName: string | null };
type Status = { factors: Factor[]; currentLevel: string | null; nextLevel: string | null };
type Enrolling = { factorId: string; qr: string; secret: string };

async function send(method: string, body?: unknown): Promise<{ ok: boolean; data: Record<string, unknown> | null }> {
  const res = await fetch("/api/mfa", {
    method,
    headers: body ? { "content-type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  }).catch(() => null);
  return { ok: !!res?.ok, data: res ? await res.json().catch(() => null) : null };
}

const message = (data: Record<string, unknown> | null, fallback: string) =>
  ((data?.error as { message?: string } | undefined)?.message ?? fallback) as string;

/** 15 Dec (M42): two-step sign-in (an authenticator app's code, Supabase TOTP). Hosted only. Turning it on
 *  shows a QR code to scan, then asks for a code to confirm. With it on, a session signed in with only a
 *  password is at the first level; confirming a code here steps it up, which admin actions need. */
export function TwoStepCard() {
  const router = useRouter();
  const [status, setStatus] = useState<Status | null>(null);
  const [enrolling, setEnrolling] = useState<Enrolling | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  const load = useCallback(async () => {
    const { ok, data } = await send("GET");
    if (ok && data) setStatus(data as unknown as Status);
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  const verified = status?.factors.find((f) => f.status === "verified") ?? null;
  const steppedUp = status?.currentLevel === "aal2";
  // The factor a code goes to: the one being set up, else the one to step this session up with.
  const target = enrolling?.factorId ?? (verified && !steppedUp ? verified.id : null);

  const start = async () => {
    setBusy(true);
    setError(undefined);
    const { ok, data } = await send("POST", { action: "enroll" });
    setBusy(false);
    if (!ok || !data) return setError(message(data, "Couldn't start two-step sign-in."));
    setEnrolling(data as unknown as Enrolling);
  };

  const confirm = async () => {
    if (!target) return;
    setBusy(true);
    setError(undefined);
    const { ok, data } = await send("POST", { action: "verify", factorId: target, code });
    setBusy(false);
    if (!ok) return setError(message(data, "That code didn't match."));
    setEnrolling(null);
    setCode("");
    await load();
    router.refresh();
  };

  const turnOff = async () => {
    if (!verified) return;
    setBusy(true);
    setError(undefined);
    const { ok, data } = await send("DELETE", { factorId: verified.id });
    setBusy(false);
    if (!ok) return setError(message(data, "Couldn't turn two-step sign-in off."));
    await load();
    router.refresh();
  };

  const description = verified
    ? steppedUp
      ? "On. This session is confirmed with a code."
      : "On. Confirm a code to use admin actions in this session."
    : "Off. Add a code from an authenticator app to signing in. Admins need it.";

  return (
    <Card className="p-5 sm:p-6" aria-labelledby="two-step-title">
      <CardHeader id="two-step-title" title="Two-step sign-in" description={status ? description : "Checking…"} />

      {enrolling ? (
        <div className="mt-4 flex flex-col gap-3">
          <p className="text-small text-ink-2">Scan this with an authenticator app (1Password, Google Authenticator, Authy), then enter the code it shows.</p>
          {/* A plain <img>: a data URI from Supabase, nothing for next/image to optimise. */}
          <img src={enrolling.qr} alt="QR code for your authenticator app" width={180} height={180} className="border-2 border-edge bg-white p-2" />
          <p className="text-small text-ink-2">
            Or type this key: <span className="font-mono break-all text-ink">{enrolling.secret}</span>
          </p>
        </div>
      ) : null}

      {target ? (
        <div className="mt-4 flex flex-wrap items-end gap-3">
          <div>
            <Label htmlFor="two-step-code">6-digit code</Label>
            <Input
              id="two-step-code"
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={6}
              className="max-w-36 font-mono tabular-nums"
              value={code}
              onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
              invalid={!!error}
              aria-describedby={error ? "two-step-error" : undefined}
            />
          </div>
          <Button busy={busy} disabled={code.length !== 6} onClick={confirm}>
            Confirm code
          </Button>
          {enrolling ? (
            <Button variant="ghost" onClick={() => setEnrolling(null)}>
              Cancel
            </Button>
          ) : null}
        </div>
      ) : null}

      <FieldError id="two-step-error">{error}</FieldError>

      {status && !verified && !enrolling ? (
        <div className="mt-4">
          <Button variant="secondary" busy={busy} onClick={start}>
            Turn on two-step sign-in
          </Button>
        </div>
      ) : null}
      {verified && steppedUp ? (
        <div className="mt-4">
          <Button variant="ghost" busy={busy} onClick={turnOff}>
            Turn off two-step sign-in
          </Button>
        </div>
      ) : null}
    </Card>
  );
}

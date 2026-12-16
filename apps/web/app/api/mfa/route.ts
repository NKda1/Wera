import { hostedMode } from "@/lib/server/env";
import { supabaseServer } from "@/lib/supabase/server";

// 15 Dec (M42): two-step sign-in (Supabase MFA, an authenticator app's TOTP code). Hosted only: self-hosted
// WERA has no sign-in. The Settings card (`TwoStepCard`) drives it:
//   GET              the account's factors, and the session's level now and what it could reach
//   POST enroll      a new authenticator: its QR code (an SVG data URI) and the secret, to type in instead
//   POST verify      a code for a factor: confirms a new one, or steps this session up to aal2
//   DELETE           removes a factor (Supabase asks for aal2 first when a verified one exists)
// Admin actions need aal2 (`api/admin.py` on the agent), so an admin turns this on, then confirms a code.

type Body = { action?: string; factorId?: string; code?: string };

const fail = (status: number, code: string, message: string) => Response.json({ error: { code, message } }, { status });

async function client() {
  if (!hostedMode()) return null;
  const supabase = await supabaseServer();
  const { data } = await supabase.auth.getClaims();
  return data?.claims?.sub ? supabase : null;
}

export async function GET(): Promise<Response> {
  const supabase = await client();
  if (!supabase) return fail(404, "NOT_FOUND", "Two-step sign-in is for hosted WERA.");
  const [{ data: factors, error }, { data: level }] = await Promise.all([supabase.auth.mfa.listFactors(), supabase.auth.mfa.getAuthenticatorAssuranceLevel()]);
  if (error) return fail(502, "MFA_FAILED", "Couldn't read your two-step sign-in. Try again.");
  return Response.json({
    factors: (factors?.totp ?? []).map((f) => ({ id: f.id, status: f.status, friendlyName: f.friendly_name ?? null })),
    currentLevel: level?.currentLevel ?? null,
    nextLevel: level?.nextLevel ?? null,
  });
}

export async function POST(req: Request): Promise<Response> {
  const supabase = await client();
  if (!supabase) return fail(404, "NOT_FOUND", "Two-step sign-in is for hosted WERA.");
  const body = (await req.json().catch(() => ({}))) as Body;

  if (body.action === "enroll") {
    // An earlier, never-confirmed attempt is dropped first, so starting again always works.
    const { data: factors } = await supabase.auth.mfa.listFactors();
    for (const f of factors?.all ?? []) if (f.status === "unverified") await supabase.auth.mfa.unenroll({ factorId: f.id });
    const { data, error } = await supabase.auth.mfa.enroll({ factorType: "totp", friendlyName: `WERA ${new Date().toISOString().slice(0, 10)}` });
    if (error || !data) return fail(502, "MFA_FAILED", error?.message ?? "Couldn't start two-step sign-in. Try again.");
    return Response.json({ factorId: data.id, qr: data.totp.qr_code, secret: data.totp.secret });
  }

  if (body.action === "verify") {
    const code = String(body.code ?? "").replace(/\s+/g, "");
    if (!body.factorId || !/^\d{6}$/.test(code)) return fail(400, "VALIDATION", "Enter the 6-digit code from your authenticator app.");
    // The session's cookies are rewritten at aal2 by this call (`supabaseServer` writes them in a route).
    const { error } = await supabase.auth.mfa.challengeAndVerify({ factorId: body.factorId, code });
    if (error) return fail(400, "MFA_CODE", "That code didn't match. Check the time on your phone and try the newest code.");
    return Response.json({ ok: true });
  }

  return fail(400, "VALIDATION", "Unknown action.");
}

export async function DELETE(req: Request): Promise<Response> {
  const supabase = await client();
  if (!supabase) return fail(404, "NOT_FOUND", "Two-step sign-in is for hosted WERA.");
  const body = (await req.json().catch(() => ({}))) as Body;
  if (!body.factorId) return fail(400, "VALIDATION", "Which factor?");
  const { error } = await supabase.auth.mfa.unenroll({ factorId: body.factorId });
  if (error) return fail(403, "MFA_FAILED", "Confirm a code first (turning two-step off needs it), then try again.");
  return Response.json({ ok: true });
}

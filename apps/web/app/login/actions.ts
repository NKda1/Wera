"use server";

import { supabaseServer } from "@/lib/supabase/server";
import { publicUrl } from "@/lib/server/env";

export type LoginState = { status: "idle" } | { status: "sent"; email: string } | { status: "error"; message: string };

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

// Emails a one-time sign-in link (magic link). No password is ever asked for or stored.
export async function sendSignInLink(_previous: LoginState, formData: FormData): Promise<LoginState> {
  const email = String(formData.get("email") ?? "").trim().toLowerCase();
  if (!EMAIL.test(email)) return { status: "error", message: "Enter the email address you use with WERA." };

  const supabase = await supabaseServer();
  const next = String(formData.get("next") ?? "/jobs");
  const landing = next.startsWith("/") && !next.startsWith("//") ? next : "/jobs";
  const { error } = await supabase.auth.signInWithOtp({
    email,
    options: { emailRedirectTo: `${publicUrl()}/auth/callback?next=${encodeURIComponent(landing)}`, shouldCreateUser: true },
  });
  if (error) return { status: "error", message: "Couldn't send the link. Try again in a minute." };
  return { status: "sent", email };
}

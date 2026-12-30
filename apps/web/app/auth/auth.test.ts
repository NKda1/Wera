import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";
import { supabaseCookieOptions } from "@/lib/server/env";

// Sign-up, sign-in, reset and sign-out (1 Dec). Supabase is a stand-in here: no request leaves the
// test, and no email is sent. Each test says what the fake `auth` answers and checks where the route
// sends the person, and with which cookies.

type CookieAdapter = {
  setAll: (
    toSet: { name: string; value: string; options?: Record<string, unknown> }[],
    headers?: Record<string, string>,
  ) => void;
};

const ssr = vi.hoisted(() => ({ auth: {} as Record<string, unknown>, cookies: null as CookieAdapter | null }));

vi.mock("@supabase/ssr", () => ({
  createServerClient: vi.fn((_url: string, _key: string, options: { cookies: CookieAdapter }) => {
    ssr.cookies = options.cookies;
    return { auth: ssr.auth };
  }),
}));

import { GET as confirm } from "./confirm/route";
import { POST as changeEmail } from "./email/route";
import { POST as magic } from "./magic/route";
import { POST as password } from "./password/route";
import { POST as reset } from "./reset/route";
import { POST as resend } from "./resend/route";
import { POST as signout } from "./signout/route";
import { POST as updatePassword } from "./update-password/route";

const ENV = {
  NEXT_PUBLIC_SUPABASE_URL: "https://example.supabase.co",
  NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_test",
  WERA_PUBLIC_URL: "https://wera.test",
};
const SESSION = { name: "sb-example-auth-token", value: "session", options: { path: "/" } };

function get(path: string): NextRequest {
  return new NextRequest(`https://wera.test${path}`);
}

function post(path: string, fields: Record<string, string>, cookie?: string): NextRequest {
  const body = new FormData();
  for (const [name, value] of Object.entries(fields)) body.set(name, value);
  return new NextRequest(`https://wera.test${path}`, { method: "POST", body, headers: cookie ? { cookie } : undefined });
}

function where(response: Response): URL {
  return new URL(response.headers.get("location") ?? "");
}

function authError(code: string) {
  return { message: code, status: 400, code };
}

describe("auth routes", () => {
  const saved: Record<string, string | undefined> = {};

  beforeEach(() => {
    for (const key of Object.keys(ENV)) saved[key] = process.env[key];
    Object.assign(process.env, ENV);
    ssr.auth = {};
    ssr.cookies = null;
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    for (const [key, value] of Object.entries(saved)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  });

  it("keeps Supabase session cookies HttpOnly and Secure in production", () => {
    vi.stubEnv("NODE_ENV", "production");
    expect(supabaseCookieOptions()).toEqual({ httpOnly: true, secure: true, sameSite: "lax" });
    vi.stubEnv("NODE_ENV", "test");
    expect(supabaseCookieOptions()).toEqual({ httpOnly: true, secure: false, sameSite: "lax" });
  });

  describe("/auth/confirm", () => {
    it("checks the token hash and lands on next with the session cookies", async () => {
      const verifyOtp = vi.fn(async () => {
        ssr.cookies?.setAll([SESSION], {
          "Cache-Control": "private, no-cache, no-store, must-revalidate, max-age=0",
          Expires: "0",
          Pragma: "no-cache",
        });
        return { data: {}, error: null };
      });
      ssr.auth = { verifyOtp };
      const response = await confirm(get("/auth/confirm?token_hash=abc123&type=email&next=%2Fonboarding"));
      expect(verifyOtp).toHaveBeenCalledWith({ type: "email", token_hash: "abc123" });
      expect(where(response).href).toBe("https://wera.test/onboarding");
      expect(response.cookies.get(SESSION.name)?.value).toBe("session");
      expect(response.headers.get("cache-control")).toContain("private");
      expect(response.headers.get("expires")).toBe("0");
      expect(response.headers.get("pragma")).toBe("no-cache");
    });

    it("sends a reset link on to choose a new password by default", async () => {
      ssr.auth = { verifyOtp: vi.fn(async () => ({ data: {}, error: null })) };
      const response = await confirm(get("/auth/confirm?token_hash=abc123&type=recovery"));
      expect(where(response).pathname).toBe("/reset-password");
    });

    it("sends a used or expired link back to sign in", async () => {
      ssr.auth = { verifyOtp: vi.fn(async () => ({ data: {}, error: authError("otp_expired") })) };
      const response = await confirm(get("/auth/confirm?token_hash=abc123&type=email&next=%2Fonboarding"));
      expect(where(response).pathname).toBe("/login");
      expect(where(response).searchParams.get("error")).toBe("link");
      expect(response.cookies.getAll()).toHaveLength(0);
    });

    it("refuses a link with no token hash or an unknown type, without asking Supabase", async () => {
      const verifyOtp = vi.fn();
      ssr.auth = { verifyOtp };
      for (const path of ["/auth/confirm?type=email", "/auth/confirm?token_hash=abc123", "/auth/confirm?token_hash=abc123&type=sms"]) {
        const response = await confirm(get(path));
        expect(where(response).search).toBe("?error=link");
      }
      expect(verifyOtp).not.toHaveBeenCalled();
    });

    // Supabase's default email template goes through its own /verify, which comes back with a PKCE
    // code, not a token hash (3 Dec). Reset links bounced to sign in until this was accepted.
    it("exchanges a ?code= link and lands on next with the session cookies", async () => {
      const exchangeCodeForSession = vi.fn(async () => {
        ssr.cookies?.setAll([SESSION]);
        return { data: {}, error: null };
      });
      const verifyOtp = vi.fn();
      ssr.auth = { exchangeCodeForSession, verifyOtp };
      const response = await confirm(get("/auth/confirm?code=pkce-code&next=%2Freset-password"));
      expect(exchangeCodeForSession).toHaveBeenCalledWith("pkce-code");
      expect(verifyOtp).not.toHaveBeenCalled();
      expect(where(response).href).toBe("https://wera.test/reset-password");
      expect(response.cookies.get(SESSION.name)?.value).toBe("session");
    });

    it("sends a ?code= link with no next to the jobs, and a refused code back to sign in", async () => {
      ssr.auth = { exchangeCodeForSession: vi.fn(async () => ({ data: {}, error: null })) };
      expect(where(await confirm(get("/auth/confirm?code=pkce-code"))).href).toBe("https://wera.test/jobs");
      ssr.auth = { exchangeCodeForSession: vi.fn(async () => ({ data: {}, error: authError("bad_code_verifier") })) };
      const refused = await confirm(get("/auth/confirm?code=pkce-code&next=%2Freset-password"));
      expect(where(refused).search).toBe("?error=link");
      expect(refused.cookies.getAll()).toHaveLength(0);
    });

    it("sends a link Supabase itself refused back to sign in, without asking it again", async () => {
      const verifyOtp = vi.fn();
      const exchangeCodeForSession = vi.fn();
      ssr.auth = { verifyOtp, exchangeCodeForSession };
      const response = await confirm(
        get("/auth/confirm?error=access_denied&error_code=otp_expired&error_description=Email+link+is+invalid+or+has+expired"),
      );
      expect(where(response).pathname).toBe("/login");
      expect(where(response).searchParams.get("error")).toBe("link");
      expect(verifyOtp).not.toHaveBeenCalled();
      expect(exchangeCodeForSession).not.toHaveBeenCalled();
    });

    it("never sends the person to another site", async () => {
      ssr.auth = { verifyOtp: vi.fn(async () => ({ data: {}, error: null })) };
      for (const next of ["//evil.com", "/\\evil.com", "/\t/evil.com", "https://evil.com"]) {
        const response = await confirm(get(`/auth/confirm?token_hash=abc123&type=email&next=${encodeURIComponent(next)}`));
        expect(where(response).href).toBe("https://wera.test/jobs");
      }
    });
  });

  describe("/auth/password", () => {
    const create = { email: "New@Example.com", password: "long-enough-1", intent: "create", next: "/jobs" };
    const signin = { email: "someone@example.com", password: "long-enough-1", intent: "signin", next: "/jobs" };

    it("asks for the confirmation link to come back through /auth/confirm, on to onboarding", async () => {
      const signUp = vi.fn(async () => ({ data: { user: { identities: [{ id: "1" }] }, session: null }, error: null }));
      ssr.auth = { signUp };
      const response = await password(post("/auth/password", create));
      expect(signUp).toHaveBeenCalledWith({
        email: "new@example.com",
        password: "long-enough-1",
        options: { emailRedirectTo: "https://wera.test/auth/confirm?next=%2Fonboarding" },
      });
      expect(response.status).toBe(303);
      expect(where(response).searchParams.get("error")).toBe("confirm");
    });

    // 19 Dec: "What did you study?" from the landing page rides into onboarding. WERA's confirmation email
    // links to /onboarding itself (`email/auth_templates.py`), so the field is kept on the user as well.
    it("carries a known study field through the confirmation link, and drops an unknown one", async () => {
      const signUp = vi.fn(async () => ({ data: { user: { identities: [{ id: "1" }] }, session: null }, error: null }));
      ssr.auth = { signUp };
      await password(post("/auth/password", { ...create, field: "law" }));
      expect(signUp).toHaveBeenLastCalledWith(
        expect.objectContaining({
          options: { emailRedirectTo: "https://wera.test/auth/confirm?next=%2Fonboarding%3Ffield%3Dlaw", data: { study_field: "law" } },
        }),
      );
      await password(post("/auth/password", { ...create, field: "../x" }));
      expect(signUp).toHaveBeenLastCalledWith(expect.objectContaining({ options: { emailRedirectTo: "https://wera.test/auth/confirm?next=%2Fonboarding" } }));
    });

    it("keeps the email and the study field when a sign-up goes back to the form", async () => {
      ssr.auth = { signUp: vi.fn(async () => ({ data: { user: null, session: null }, error: authError("weak_password") })) };
      const back = where(await password(post("/auth/password", { ...create, field: "law" })));
      expect(back.searchParams.get("email")).toBe("new@example.com");
      expect(back.searchParams.get("field")).toBe("law");
    });

    it("says when the email already has an account", async () => {
      ssr.auth = { signUp: vi.fn(async () => ({ data: { user: { identities: [] }, session: null }, error: null })) };
      const response = await password(post("/auth/password", create));
      expect(where(response).searchParams.get("error")).toBe("exists");
    });

    it.each([
      ["email_address_not_authorized", "mailer"],
      ["over_email_send_rate_limit", "ratelimit"],
      ["over_request_rate_limit", "ratelimit"],
      ["weak_password", "weak"],
      ["user_already_exists", "exists"],
      ["unexpected_failure", "create"],
    ])("passes on a sign-up refused with %s as ?error=%s", async (code, key) => {
      ssr.auth = { signUp: vi.fn(async () => ({ data: { user: null, session: null }, error: authError(code) })) };
      const response = await password(post("/auth/password", create));
      expect(response.status).toBe(303);
      expect(where(response).pathname).toBe("/login");
      expect(where(response).searchParams.get("error")).toBe(key);
      expect(where(response).searchParams.get("mode")).toBe("create");
    });

    it.each([
      ["email_not_confirmed", "unconfirmed"],
      ["over_request_rate_limit", "busy"],
      ["invalid_credentials", "signin"],
    ])("passes on a sign-in refused with %s as ?error=%s", async (code, key) => {
      ssr.auth = { signInWithPassword: vi.fn(async () => ({ data: {}, error: authError(code) })) };
      const response = await password(post("/auth/password", signin));
      expect(where(response).searchParams.get("error")).toBe(key);
    });

    it("signs in and lands on next with the session cookies", async () => {
      ssr.auth = {
        signInWithPassword: vi.fn(async () => {
          ssr.cookies?.setAll([SESSION]);
          return { data: {}, error: null };
        }),
      };
      const response = await password(post("/auth/password", { ...signin, next: "/tracker" }));
      expect(response.status).toBe(303);
      expect(where(response).href).toBe("https://wera.test/tracker");
      expect(response.cookies.get(SESSION.name)?.value).toBe("session");
    });
  });

  describe("/auth/reset", () => {
    it("asks for the reset link to come back through /auth/confirm, on to /reset-password", async () => {
      const resetPasswordForEmail = vi.fn(async () => ({ data: {}, error: null }));
      ssr.auth = { resetPasswordForEmail };
      const response = await reset(post("/auth/reset", { email: "someone@example.com" }));
      expect(resetPasswordForEmail).toHaveBeenCalledWith("someone@example.com", {
        redirectTo: "https://wera.test/auth/confirm?next=%2Freset-password",
      });
      expect(where(response).searchParams.get("error")).toBe("sent");
    });

    it.each([
      ["over_email_send_rate_limit", "ratelimit"],
      ["email_address_not_authorized", "mailer"],
      ["unexpected_failure", "reset"],
    ])("passes on a send refused with %s as ?error=%s", async (code, key) => {
      ssr.auth = { resetPasswordForEmail: vi.fn(async () => ({ data: {}, error: authError(code) })) };
      const response = await reset(post("/auth/reset", { email: "someone@example.com" }));
      expect(response.status).toBe(303);
      expect(where(response).searchParams.get("mode")).toBe("reset");
      expect(where(response).searchParams.get("error")).toBe(key);
    });
  });

  describe("/auth/resend", () => {
    it("sends the confirmation link again, through /auth/confirm", async () => {
      const resendLink = vi.fn(async () => ({ data: {}, error: null }));
      ssr.auth = { resend: resendLink };
      const response = await resend(post("/auth/resend", { email: "Someone@Example.com " }));
      expect(resendLink).toHaveBeenCalledWith({
        type: "signup",
        email: "someone@example.com",
        options: { emailRedirectTo: "https://wera.test/auth/confirm?next=%2Fonboarding" },
      });
      expect(response.status).toBe(303);
      expect(where(response).pathname).toBe("/login");
      expect(where(response).searchParams.get("error")).toBe("sent-confirm");
    });

    it("passes on a rate limit, and refuses a bad address without asking Supabase", async () => {
      const resendLink = vi.fn(async () => ({ data: {}, error: authError("over_email_send_rate_limit") }));
      ssr.auth = { resend: resendLink };
      expect(where(await resend(post("/auth/resend", { email: "someone@example.com" }))).searchParams.get("error")).toBe("ratelimit");
      expect(where(await resend(post("/auth/resend", { email: "not-an-email" }))).searchParams.get("error")).toBe("invalid");
      expect(resendLink).toHaveBeenCalledTimes(1);
    });
  });

  describe("/auth/signout", () => {
    const COOKIES = "sb-example-auth-token.0=a; sb-example-auth-token.1=b; sb-example-auth-token-code-verifier=c; theme=dark";

    function expired(response: Response): string[] {
      return response.headers
        .getSetCookie()
        .filter((line) => /Max-Age=0/i.test(line))
        .map((line) => line.split("=")[0]);
    }

    it("ends every session and sends the person to the landing page with a 303, clearing the cookies", async () => {
      const signOut = vi.fn(async () => {
        ssr.cookies?.setAll([{ name: SESSION.name, value: "", options: { path: "/", maxAge: 0 } }]);
        return { error: null };
      });
      ssr.auth = { signOut };
      const response = await signout(post("/auth/signout", {}, COOKIES));
      expect(signOut).toHaveBeenCalledWith({ scope: "global" });
      expect(response.status).toBe(303);
      expect(where(response).href).toBe("https://wera.test/");
      expect(response.headers.get("cache-control")).toBe("no-store");
      expect(response.headers.get("set-cookie")).toMatch(new RegExp(`${SESSION.name}=;.*Max-Age=0`, "i"));
      expect(expired(response)).toEqual(
        expect.arrayContaining(["sb-example-auth-token.0", "sb-example-auth-token.1", "sb-example-auth-token-code-verifier"]),
      );
      expect(expired(response)).not.toContain("theme");
    });

    it.each([
      ["returns an error", async () => ({ error: authError("session_not_found") })],
      [
        "throws",
        async () => {
          throw new Error("network");
        },
      ],
    ])("still clears every sb- cookie when Supabase %s", async (_how, signOut) => {
      ssr.auth = { signOut: vi.fn(signOut) };
      const response = await signout(post("/auth/signout", {}, COOKIES));
      expect(response.status).toBe(303);
      expect(where(response).href).toBe("https://wera.test/");
      expect(expired(response).sort()).toEqual(["sb-example-auth-token-code-verifier", "sb-example-auth-token.0", "sb-example-auth-token.1"]);
    });
  });

  describe("/auth/update-password", () => {
    const fields = { password: "long-enough-1", confirm: "long-enough-1" };

    it.each([
      [{ password: "long-enough-1", confirm: "long-enough-2" }, "mismatch"],
      [{ password: "short", confirm: "short" }, "short"],
    ])("refuses %o as ?error=%s without asking Supabase", async (form, key) => {
      const updateUser = vi.fn();
      ssr.auth = { updateUser };
      const response = await updatePassword(post("/auth/update-password", form));
      expect(response.status).toBe(303);
      expect(where(response).pathname).toBe("/reset-password");
      expect(where(response).searchParams.get("error")).toBe(key);
      expect(updateUser).not.toHaveBeenCalled();
    });

    it.each([
      ["same_password", "same"],
      ["weak_password", "weak"],
      ["reauthentication_needed", "expired"],
      ["session_not_found", "expired"],
      ["unexpected_failure", "update"],
    ])("passes on a new password refused with %s as ?error=%s", async (code, key) => {
      ssr.auth = { updateUser: vi.fn(async () => ({ data: { user: null }, error: authError(code) })) };
      const response = await updatePassword(post("/auth/update-password", fields));
      expect(response.status).toBe(303);
      expect(where(response).pathname).toBe("/reset-password");
      expect(where(response).searchParams.get("error")).toBe(key);
    });

    it("says the link has run out when there is no session", async () => {
      const missing = { message: "Auth session missing!", name: "AuthSessionMissingError", status: 400, code: undefined };
      ssr.auth = { updateUser: vi.fn(async () => ({ data: { user: null }, error: missing })) };
      const response = await updatePassword(post("/auth/update-password", fields));
      expect(where(response).searchParams.get("error")).toBe("expired");
    });

    it("saves the password and lands on the jobs with a notice", async () => {
      const updateUser = vi.fn(async () => ({ data: { user: {} }, error: null }));
      ssr.auth = { updateUser };
      const response = await updatePassword(post("/auth/update-password", fields));
      expect(updateUser).toHaveBeenCalledWith({ password: "long-enough-1" });
      expect(response.status).toBe(303);
      expect(where(response).href).toBe("https://wera.test/jobs?notice=password");
    });
  });

  // 5 Dec: the sign-in link, the email change from Settings, and an invited person's first password.
  describe("/auth/magic", () => {
    it("asks for a sign-in link for an existing account, through /auth/confirm, on to next", async () => {
      const signInWithOtp = vi.fn(async () => ({ data: {}, error: null }));
      ssr.auth = { signInWithOtp };
      const response = await magic(post("/auth/magic", { email: " Jane@Example.com ", next: "/review" }));
      expect(signInWithOtp).toHaveBeenCalledWith({
        email: "jane@example.com",
        options: { shouldCreateUser: false, emailRedirectTo: "https://wera.test/auth/confirm?next=%2Freview" },
      });
      expect(response.status).toBe(303);
      expect(where(response).search).toBe("?mode=link&error=sent-link");
    });

    it("answers an address with no account as sent, so the page doesn't say who is registered", async () => {
      ssr.auth = { signInWithOtp: vi.fn(async () => ({ data: {}, error: authError("otp_disabled") })) };
      expect(where(await magic(post("/auth/magic", { email: "nobody@example.com" }))).searchParams.get("error")).toBe("sent-link");
    });

    it("passes on a rate limit, and refuses a bad address without asking Supabase", async () => {
      ssr.auth = { signInWithOtp: vi.fn(async () => ({ data: {}, error: authError("over_email_send_rate_limit") })) };
      expect(where(await magic(post("/auth/magic", { email: "jane@example.com" }))).searchParams.get("error")).toBe("ratelimit");
      const signInWithOtp = vi.fn();
      ssr.auth = { signInWithOtp };
      expect(where(await magic(post("/auth/magic", { email: "not-an-email" }))).searchParams.get("error")).toBe("invalid-email");
      expect(signInWithOtp).not.toHaveBeenCalled();
    });
  });

  // 15 Dec (M42): Cloudflare Turnstile on creating an account and on asking for a sign-in link.
  describe("the bot check", () => {
    const create = { email: "new@example.com", password: "long-enough-1", intent: "create", next: "/jobs" };
    afterEach(() => {
      delete process.env.TURNSTILE_SECRET_KEY;
      vi.unstubAllGlobals();
    });

    it("refuses a create or a sign-in link whose token Cloudflare doesn't pass, without asking Supabase", async () => {
      process.env.TURNSTILE_SECRET_KEY = "secret-1";
      const siteverify = vi.fn(async () => Response.json({ success: false }));
      vi.stubGlobal("fetch", siteverify);
      const signUp = vi.fn();
      const signInWithOtp = vi.fn();
      ssr.auth = { signUp, signInWithOtp };
      const created = await password(post("/auth/password", { ...create, "cf-turnstile-response": "bad" }));
      expect(where(created).searchParams.get("error")).toBe("bot");
      const linked = await magic(post("/auth/magic", { email: "jane@example.com" }));
      expect(where(linked).searchParams.get("error")).toBe("bot");
      expect(signUp).not.toHaveBeenCalled();
      expect(signInWithOtp).not.toHaveBeenCalled();
      expect(siteverify).toHaveBeenCalledTimes(1); // the link form sent no token, so Cloudflare wasn't asked
    });

    it("lets a passed token through, and never checks a password sign-in", async () => {
      process.env.TURNSTILE_SECRET_KEY = "secret-1";
      const siteverify = vi.fn(async () => Response.json({ success: true }));
      vi.stubGlobal("fetch", siteverify);
      ssr.auth = {
        signUp: vi.fn(async () => ({ data: { user: { identities: [{ id: "1" }] }, session: null }, error: null })),
        signInWithPassword: vi.fn(async () => ({ data: {}, error: null })),
      };
      const created = await password(post("/auth/password", { ...create, "cf-turnstile-response": "good" }));
      expect(where(created).searchParams.get("error")).toBe("confirm");
      const signedIn = await password(post("/auth/password", { ...create, intent: "signin" }));
      expect(where(signedIn).pathname).toBe("/jobs");
      expect(siteverify).toHaveBeenCalledTimes(1);
    });
  });

  describe("/auth/email", () => {
    const signedIn = (email: string) => vi.fn(async () => ({ data: { user: { email } }, error: null }));

    it("asks Supabase to confirm the new address, coming back to Settings with a notice", async () => {
      const updateUser = vi.fn(async () => ({ data: {}, error: null }));
      ssr.auth = { getUser: signedIn("old@example.com"), updateUser };
      const response = await changeEmail(post("/auth/email", { email: "New@Example.com" }, "sb=1"));
      expect(updateUser).toHaveBeenCalledWith(
        { email: "new@example.com" },
        { emailRedirectTo: "https://wera.test/auth/confirm?next=%2Fsettings%3Fnotice%3Demail-changed" },
      );
      expect(response.status).toBe(303);
      expect(where(response).href).toBe("https://wera.test/settings?notice=email-sent");
    });

    it("says when the address is already the sign-in email, or already has an account", async () => {
      const updateUser = vi.fn(async () => ({ data: {}, error: authError("email_exists") }));
      ssr.auth = { getUser: signedIn("jane@example.com"), updateUser };
      expect(where(await changeEmail(post("/auth/email", { email: "jane@example.com" }))).search).toBe("?notice=email-same");
      expect(updateUser).not.toHaveBeenCalled();
      expect(where(await changeEmail(post("/auth/email", { email: "taken@example.com" }))).search).toBe("?notice=email-taken");
    });

    it("needs a session and a valid address", async () => {
      const updateUser = vi.fn();
      ssr.auth = { getUser: vi.fn(async () => ({ data: { user: null }, error: null })), updateUser };
      expect(where(await changeEmail(post("/auth/email", { email: "new@example.com" }))).search).toBe("?notice=email-signin");
      expect(where(await changeEmail(post("/auth/email", { email: "nope" }))).search).toBe("?notice=email-invalid");
      expect(updateUser).not.toHaveBeenCalled();
    });
  });

  describe("an accepted invitation", () => {
    it("sets the first password and goes on to onboarding, keeping the invitation on an error", async () => {
      ssr.auth = { updateUser: vi.fn(async () => ({ data: {}, error: null })) };
      const saved = await updatePassword(post("/auth/update-password", { password: "a-long-password", confirm: "a-long-password", invited: "1" }));
      expect(where(saved).href).toBe("https://wera.test/onboarding");
      const mismatch = await updatePassword(post("/auth/update-password", { password: "a-long-password", confirm: "other-password", invited: "1" }));
      expect(where(mismatch).search).toBe("?invited=1&error=mismatch");
    });
  });
});

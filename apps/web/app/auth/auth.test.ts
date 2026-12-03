import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

// Sign-up, sign-in, reset and sign-out (1 Dec). Supabase is a stand-in here: no request leaves the
// test, and no email is sent. Each test says what the fake `auth` answers and checks where the route
// sends the person, and with which cookies.

type CookieAdapter = { setAll: (toSet: { name: string; value: string; options?: Record<string, unknown> }[]) => void };

const ssr = vi.hoisted(() => ({ auth: {} as Record<string, unknown>, cookies: null as CookieAdapter | null }));

vi.mock("@supabase/ssr", () => ({
  createServerClient: vi.fn((_url: string, _key: string, options: { cookies: CookieAdapter }) => {
    ssr.cookies = options.cookies;
    return { auth: ssr.auth };
  }),
}));

import { GET as confirm } from "./confirm/route";
import { POST as password } from "./password/route";
import { POST as reset } from "./reset/route";
import { POST as resend } from "./resend/route";
import { POST as signout } from "./signout/route";

const ENV = {
  NEXT_PUBLIC_SUPABASE_URL: "https://example.supabase.co",
  NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_test",
  WERA_PUBLIC_URL: "https://wera.test",
};
const SESSION = { name: "sb-example-auth-token", value: "session", options: { path: "/" } };

function get(path: string): NextRequest {
  return new NextRequest(`https://wera.test${path}`);
}

function post(path: string, fields: Record<string, string>): NextRequest {
  const body = new FormData();
  for (const [name, value] of Object.entries(fields)) body.set(name, value);
  return new NextRequest(`https://wera.test${path}`, { method: "POST", body });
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
    for (const [key, value] of Object.entries(saved)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  });

  describe("/auth/confirm", () => {
    it("checks the token hash and lands on next with the session cookies", async () => {
      const verifyOtp = vi.fn(async () => {
        ssr.cookies?.setAll([SESSION]);
        return { data: {}, error: null };
      });
      ssr.auth = { verifyOtp };
      const response = await confirm(get("/auth/confirm?token_hash=abc123&type=email&next=%2Fonboarding"));
      expect(verifyOtp).toHaveBeenCalledWith({ type: "email", token_hash: "abc123" });
      expect(where(response).href).toBe("https://wera.test/onboarding");
      expect(response.cookies.get(SESSION.name)?.value).toBe("session");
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
    it("ends the session and sends the person to sign in with a 303, clearing the cookies", async () => {
      const signOut = vi.fn(async () => {
        ssr.cookies?.setAll([{ name: SESSION.name, value: "", options: { path: "/", maxAge: 0 } }]);
        return { error: null };
      });
      ssr.auth = { signOut };
      const response = await signout(post("/auth/signout", {}));
      expect(signOut).toHaveBeenCalled();
      expect(response.status).toBe(303);
      expect(where(response).href).toBe("https://wera.test/login");
      expect(response.headers.get("set-cookie")).toMatch(new RegExp(`${SESSION.name}=;.*Max-Age=0`, "i"));
    });
  });
});

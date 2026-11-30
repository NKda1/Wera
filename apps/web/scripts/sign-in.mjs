#!/usr/bin/env node
// Signs in through the app's own password route and keeps the session cookies, so tests and checks can
// read the signed-in screens (30 Nov). Nothing secret is printed, and the cookies are saved outside the
// repository, in ~/.config/wera/session.json, readable by you only.
//
//   node --env-file=../../.env.local scripts/sign-in.mjs
//
// It reads WERA_TEST_EMAIL and WERA_TEST_PASSWORD (set them in .env.local; never commit them) and
// WERA_PUBLIC_URL (the app's address; defaults to http://localhost:3000).
import { chmodSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const JAR = join(homedir(), ".config", "wera", "session.json");

function base() {
  return (process.env.WERA_PUBLIC_URL || "http://localhost:3000").replace(/\/+$/, "");
}

// Posts the form the sign-in page posts. Returns the cookie pairs the app set on the redirect.
export async function signIn(email, password) {
  const body = new URLSearchParams({ email, password, intent: "signin", next: "/jobs" });
  const response = await fetch(`${base()}/auth/password`, { method: "POST", body, redirect: "manual" });
  const location = response.headers.get("location") ?? "";
  if (response.status !== 303 || location.includes("/login")) {
    throw new Error(`sign-in was refused (HTTP ${response.status}${location ? `, back to ${new URL(location).pathname}` : ""})`);
  }
  const cookies = response.headers.getSetCookie().map((cookie) => cookie.split(";")[0]);
  if (cookies.length === 0) throw new Error("sign-in gave no session cookies");
  return cookies;
}

export function saveSession(cookies) {
  mkdirSync(dirname(JAR), { recursive: true });
  writeFileSync(JAR, JSON.stringify({ base: base(), cookies, savedAt: new Date().toISOString() }), { mode: 0o600 });
  chmodSync(JAR, 0o600);
}

export function loadSession() {
  return JSON.parse(readFileSync(JAR, "utf8"));
}

// A GET to the app as the saved session. Use it for read-only checks of signed-in pages.
export async function get(path) {
  const session = loadSession();
  return fetch(`${session.base}${path}`, { headers: { cookie: session.cookies.join("; ") }, redirect: "manual" });
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const email = process.env.WERA_TEST_EMAIL;
  const password = process.env.WERA_TEST_PASSWORD;
  if (!email || !password) {
    console.error("Set WERA_TEST_EMAIL and WERA_TEST_PASSWORD (in .env.local) first.");
    process.exit(1);
  }
  try {
    saveSession(await signIn(email, password));
    console.log(`Signed in as ${email}. Session saved to ${JAR} (owner-only).`);
  } catch (error) {
    console.error(error.message);
    process.exit(1);
  }
}

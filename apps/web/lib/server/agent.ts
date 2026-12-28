import "server-only";

// Client for the WERA agent service (services/agent). Route handlers forward to the agent's
// matching route; pages and the shell read through the typed helpers below. The browser
// never talks to the agent, and the agent only answers requests carrying AGENT_TOKEN.

import type {
  AdminFeedbackList,
  AdminForecast,
  AdminOverview,
  ApplicationList,
  ApplicationWithJob,
  Contact,
  CvFile,
  CvLine,
  JobList,
  JobPreferences,
  KillSwitches,
  MasterCV,
  NavCounts,
  PersonaOptions,
  PlaceOption,
  ScoredJob,
  SearchProfile,
  SettingsResponse,
  ShortlistHead,
  ShortlistMeta,
  SiteOption,
  SuggestionList,
  UpskillsAiSummary,
  UpskillsAiSummaryState,
  UpskillsReport,
} from "../types";
import { requireAccountIfHosted } from "./account";
import { agentConfig } from "./env";
import { ApiError } from "./http";

const DOWN = "The WERA agent service isn't running. Start WERA with `pnpm dev`.";
const SLOW = "The agent is taking too long to answer. It may still be working — reload in a moment.";

// Every request to the agent is bounded. It wasn't, and that was a hang with no error: `fetch`
// has no default timeout, so if the agent accepted the connection and then stalled, the request
// sat there until the platform killed it and the person saw a spinner that never resolved.
//
// 30s suits almost everything, because the slow work is deferred: a Gate 1 approval returns as
// soon as the decision is saved and the pack is drafted afterwards (`Store.defer`), and an
// intake run's rows exist before its response. What's left is a database read.
const DEFAULT_TIMEOUT_MS = 30_000;

// The exception, and the one route where a person waits on a model: `cv.parse` reads a whole
// uploaded document on the writing tier, synchronously, inside the request. The agent's own
// ceiling for one task is 300s (`gateway.TASK_DEADLINE_SECONDS`), so this sits above it — the
// agent should be the thing that gives up and says why, not this fetch.
// The company brief too (18 Nov): a Serper search, up to three page reads with robots.txt first,
// then a model call, all inside the request.
// A preview read in full (21 Nov): a Serper lookup, the read ladder (a browser render at worst)
// and a score, inside the request — and approving a preview reads it first.
// 23 Nov (MATCH-04): approving a summary-only job, and "Find the full ad" on its pack, look it up first.
// 3 Dec: the Upskills AI summary is written by a model inside the POST.
// 15 Dec (M49): "Improve with Luna" rewrites a whole CV in one call inside the POST (up to 3,500 tokens).
const SLOW_ROUTES = [
  /^\/cv\/(parse|import)\b/,
  /^\/cv\/improve$/,
  /^\/applications\/[^/]+\/company-brief$/,
  /^\/jobs\/[^/]+\/(read|decision|description)$/,
  /^\/upskills\/summary$/,
];
const SLOW_TIMEOUT_MS = 330_000;

function timeoutFor(path: string): number {
  return SLOW_ROUTES.some((re) => re.test(path)) ? SLOW_TIMEOUT_MS : DEFAULT_TIMEOUT_MS;
}

type CallInit = {
  method?: string;
  body?: string;
  headers?: Record<string, string>;
  as?: { id: string; email?: string | null; emailVerified?: boolean; aal?: string | null };
};

async function call(path: string, init: CallInit = {}): Promise<Response> {
  const { url, token } = agentConfig();
  if (!token) throw new ApiError(503, "AGENT_NOT_CONFIGURED", "AGENT_TOKEN isn't set on the web server. Start WERA with `pnpm dev`.");
  // Hosted: the signed-in account, which the agent believes only because this request carries its
  // service token. Self-hosted: no account is named, and the agent answers for the local one.
  // `as` (5 Dec) names an account without a session: only for a route the agent authorises itself,
  // like the new-jobs email's signed off switch.
  const account = init.as ?? (await requireAccountIfHosted());
  try {
    return await fetch(`${url}${path}`, {
      method: init.method ?? "GET",
      headers: {
        authorization: `Bearer ${token}`,
        ...(account ? { "x-wera-user": account.id, ...(account.email ? { "x-wera-email": account.email } : {}) } : {}),
        // 15 Dec (M42): whether Supabase says the address is confirmed (an admin address counts only then),
        // and the session's assurance level (admin actions need "aal2", a second factor).
        ...(account?.email ? { "x-wera-email-verified": account.emailVerified ? "true" : "false" } : {}),
        ...(account?.aal ? { "x-wera-aal": account.aal } : {}),
        ...(init.body !== undefined ? { "content-type": "application/json" } : {}),
        ...init.headers,
      },
      body: init.body,
      cache: "no-store",
      signal: AbortSignal.timeout(timeoutFor(path)),
    });
  } catch (err) {
    // A timeout is not the agent being down: it answered the connection and then didn't finish,
    // so "start WERA with pnpm dev" would be the wrong thing to tell someone. 504, not 503.
    if (err instanceof DOMException && err.name === "TimeoutError") throw new ApiError(504, "AGENT_TIMEOUT", SLOW);
    throw new ApiError(503, "AGENT_DOWN", DOWN);
  }
}

async function json<T>(path: string, init?: { method?: string; body?: string }): Promise<T> {
  const res = await call(path, init);
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const err = data?.error;
    throw new ApiError(res.status, err?.code ?? `HTTP_${res.status}`, err?.message ?? "The agent service returned an error.", err?.fields);
  }
  return data as T;
}

/** A file the agent renders (the CV PDF), as bytes. Errors arrive as JSON, as for any route. */
async function bytes(path: string): Promise<Uint8Array> {
  const res = await call(path);
  if (!res.ok) {
    const err = (await res.json().catch(() => null))?.error;
    throw new ApiError(res.status, err?.code ?? `HTTP_${res.status}`, err?.message ?? "The agent couldn't render that file.", err?.fields);
  }
  return new Uint8Array(await res.arrayBuffer());
}

/** The new-jobs email's off switch (5 Dec): signed out, for the account the link names. The agent checks
 *  the link's token against that account, so naming another account gets a 403. */
export async function turnOffDigest(accountId: string, token: string): Promise<boolean> {
  const res = await call("/email/unsubscribe", { method: "POST", body: JSON.stringify({ token }), as: { id: accountId } });
  return res.ok;
}

/** Encodes one path segment, so an id can never reach a different agent route. */
export const seg = (value: string) => encodeURIComponent(value);

// SRCH-32: Careerjet's terms ask for the IP address and browser of the person whose action
// triggered a search, so the routes that start one pass them on. The first X-Forwarded-For hop
// when a proxy sets it; on this machine, with no proxy, the browser connected over loopback.
const SEARCH_ROUTES = [/^\/intake\/(run|score-more)$/];

export function personHeaders(req: Request): Record<string, string> {
  const ip = req.headers.get("x-forwarded-for")?.split(",")[0]?.trim() || req.headers.get("x-real-ip") || "127.0.0.1";
  return { "x-wera-person-ip": ip, "x-wera-person-ua": req.headers.get("user-agent") ?? "" };
}

/** Route handlers: pass this request to the same-shaped agent route and return its answer as is. */
export async function forward(req: Request, path: string): Promise<Response> {
  const body = req.method === "GET" || req.method === "HEAD" ? undefined : await req.text();
  const headers = SEARCH_ROUTES.some((re) => re.test(path)) ? personHeaders(req) : undefined;
  try {
    const res = await call(`${path}${new URL(req.url).search}`, { method: req.method, body: body || undefined, headers });
    return new Response(await res.text(), {
      status: res.status,
      headers: { "content-type": res.headers.get("content-type") ?? "application/json", "cache-control": "no-store" },
    });
  } catch (err) {
    if (err instanceof ApiError) return Response.json({ error: { code: err.code, message: err.message } }, { status: err.status });
    throw err;
  }
}

export const agent = {
  navCounts: () => json<NavCounts>("/nav"),
  /** SET-08 (23 Nov): whether it's up, and which source it started with (the dev handshake). */
  health: () => json<{ ok: boolean; demoMode: boolean; codeVersion?: string }>("/healthz"),
  sites: () => json<SiteOption[]>("/sites"),
  /** SRCH-11: the countries a profile can target, with what searches each. */
  places: () => json<PlaceOption[]>("/places"),
  listJobs: (status = "new", sort: "score" | "date" = "score") => json<JobList>(`/jobs?status=${seg(status)}&sort=${sort}`).then((r) => r.items),
  /** LIFE-03: the list with its count of possibly closed jobs, or (`only`) just those jobs. 21 Dec (page speed):
   * brief copies, each post cut to a few lines; a card fetches its job whole when opened (`api.getJob`). */
  jobList: (status = "new", possiblyClosed?: "only") =>
    json<JobList>(`/jobs?status=${seg(status)}&sort=score&brief=1${possiblyClosed ? `&possiblyClosed=${possiblyClosed}` : ""}`),
  getJob: (id: string) => json<ScoredJob>(`/jobs/${seg(id)}`),
  shortlistMeta: () => json<ShortlistMeta>("/jobs/meta"),
  /** 21 Dec (page speed): what the Jobs screen shows above its list, so the list needn't wait for the meta. */
  shortlistHead: () => json<ShortlistHead>("/jobs/meta/head"),
  listApplications: () => json<ApplicationList>("/applications").then((r) => r.items),
  getApplication: (id: string) => json<ApplicationWithJob>(`/applications/${seg(id)}`),
  /** EXP-01: the RenderCV file a pack's CV PDF is made from, with what it prints. No contact details. */
  cvFile: (appId: string) => json<CvFile>(`/applications/${seg(appId)}/cv-file`),
  /** The CV PDF, rendered by the agent with the contact details in it. Callers hold the approval gate (G2-03). */
  cvPdf: (appId: string) => bytes(`/applications/${seg(appId)}/cv.pdf`),
  getCv: () => json<MasterCV>("/cv"),
  cvLines: () => json<Record<string, CvLine>>("/cv/lines"),
  getContact: () => json<Contact>("/cv/contact"),
  getProfile: () => json<SearchProfile>("/profile"),
  /** PRF-07 (1 Dec): the Job Type QA's answers, or null when the account hasn't saved any. */
  persona: () =>
    json<JobPreferences>("/persona").catch((err: unknown) => {
      if (err instanceof ApiError && err.code === "NOT_ANSWERED") return null;
      throw err;
    }),
  /** The role families and industries the QA offers, labelled. */
  personaOptions: () => json<PersonaOptions>("/persona/options"),
  getSettings: () => json<SettingsResponse>("/settings"),
  /** 15 Dec (M42): the /admin page — every account, the providers' meters, the audit. 403 unless an admin
   *  (with a second factor, hosted). */
  adminOverview: () => json<AdminOverview>("/admin/overview"),
  /** 15 Dec (M46): the latest messages from the Feedback button, newest first (admin only). */
  adminFeedback: () => json<AdminFeedbackList>("/admin/feedback"),
  /** 15 Dec (M45): the quota forecast and the last balance check (admin only). */
  adminForecast: () => json<AdminForecast>("/admin/forecast"),
  /** 15 Dec (M45): the kill switches in force (admin only). */
  adminKill: () => json<KillSwitches>("/admin/kill"),
  /** 15 Dec (M43): everything the agent keeps for the account, as a zip of JSON (`GET /account/export`). */
  exportAccount: () => bytes("/account/export"),
  upskills: (days = 60, family: string | null = null) =>
    json<UpskillsReport>(`/upskills?days=${days}${family ? `&family=${encodeURIComponent(family)}` : ""}`),
  /** 3 Dec: the kept AI summary for the current Upskills report, and whether the report has moved since. */
  upskillsSummary: () => json<UpskillsAiSummaryState>("/upskills/summary"),
  /** 3 Dec: writes the AI summary for the current report with the model. Spends; budget and key errors come back as ApiError. */
  writeUpskillsSummary: () => json<UpskillsAiSummary>("/upskills/summary", { method: "POST", body: "{}" }),
  /** MATCH-13: profile changes the person's Gate 1 decisions point at. */
  learningSuggestions: () => json<SuggestionList>("/learning/suggestions"),
};

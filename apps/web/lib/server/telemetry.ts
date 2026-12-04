// Logfire for the web server: traces of its own requests and of its calls to the agent, and every
// server error Next.js captures. Loaded by `instrumentation.ts`, on the Node.js runtime only.
//
// The agent was traced and this side wasn't, so an export that failed or a route that threw was
// visible only in this terminal. Now both report to the same Logfire project, and a request's
// trace carries on into the agent: the call to it propagates W3C trace context, which the
// agent's FastAPI instrumentation picks up, so one click is one trace across both services.
//
// Not under `server-only`: that package throws outside React Server Components, and
// `instrumentation.ts` isn't one. Nothing here is imported by client code.

import { readFileSync } from "node:fs";
import path from "node:path";
import type { Attributes } from "@opentelemetry/api";
import {
  ParentBasedSampler,
  SamplingDecision,
  type ReadableSpan,
  type Sampler,
  type SpanExporter,
} from "@opentelemetry/sdk-trace-base";
import { OTLPHttpProtoTraceExporter, registerOTel } from "@vercel/otel";
import * as logfire from "logfire";

const SERVICE_NAME = "wera-web";

/** The agent's address — the same default as `env.agentConfig`, without its token, which this
 *  module has no use for (and `env.ts` is `server-only`, so it can't be imported here). */
function agentUrl(): string {
  return (process.env.AGENT_URL?.trim() || "http://127.0.0.1:8787").replace(/\/+$/, "");
}

/** The repo root: `pnpm dev` starts this server in apps/web. `WERA_ROOT` wins, as for the agent. */
function root(): string {
  return process.env.WERA_ROOT?.trim() || path.resolve(process.cwd(), "../..");
}

/** One non-secret flag from the env files the agent reads, which Next.js doesn't load. */
function rootFlag(name: string): string | undefined {
  if (process.env[name] !== undefined) return process.env[name];
  for (const file of [".env.local", ".env"]) {
    try {
      const line = readFileSync(path.join(root(), file), "utf8")
        .split(/\r?\n/)
        .find((l) => l.trim().startsWith(`${name}=`));
      if (line) return line.slice(line.indexOf("=") + 1).trim();
    } catch {
      // absent is fine: the agent's own default applies
    }
  }
  return undefined;
}

/**
 * Where to send, and with what. `LOGFIRE_TOKEN` (a deployment's secret) wins; otherwise the
 * project credential `logfire init` wrote for the agent, the same file its SDK reads. Nothing is
 * sent without a token, so WERA runs exactly as before for anyone who hasn't connected Logfire.
 * The token is passed straight to the exporter — never logged, never put in the environment.
 */
function destination(): { url: string; token: string } | null {
  if (rootFlag("LOGFIRE_ENABLED")?.toLowerCase() === "false") return null;
  let base = process.env.LOGFIRE_BASE_URL?.trim() || "";
  let token = process.env.LOGFIRE_TOKEN?.trim() || "";
  if (!token) {
    try {
      const file = JSON.parse(readFileSync(path.join(root(), ".logfire", "logfire_credentials.json"), "utf8"));
      token = typeof file.token === "string" ? file.token : "";
      base = base || (typeof file.logfire_api_url === "string" ? file.logfire_api_url : "");
    } catch {
      return null;
    }
  }
  if (!token || !base) return null;
  return { url: `${base.replace(/\/+$/, "")}/v1/traces`, token };
}

// ---- What isn't worth sending (3 Dec) ----
//
// In twelve hours of 3 Dec, 5,690 records: 524 run-progress polls, each with its fetch to the
// agent, and ~600 apiece of six bookkeeping spans Next.js emits for every request at ~0 ms. The
// agent already leaves its side of a poll out (`POLLED_URLS` in observability.py).

/** The run-progress poll the search screen makes every second or two: this server's route and
 *  the agent route it forwards to. `/cancel` and the run's start are kept — those are actions. */
const RUN_POLL_ROUTE = /^\/api\/intake\/runs\/[^/?#]+\/?(?:[?#]|$)/;
const RUN_POLL_AGENT_PATH = /\/intake\/runs\/[^/?#]+\/?(?:[?#]|$)/;

/** The incoming request is a run-progress poll (`http.target` is the raw path and query). */
export function isRunPoll(target: unknown): boolean {
  return typeof target === "string" && RUN_POLL_ROUTE.test(target);
}

/** The same, as the RegExp `@vercel/otel`'s `fetch.ignoreUrls` takes. */
export function runPollFetchPattern(agent: string = agentUrl()): RegExp {
  return new RegExp(`^${agent.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}${RUN_POLL_AGENT_PATH.source}`);
}

/** An outgoing fetch is that poll's call to the agent. */
export function isRunPollFetch(url: unknown, agent: string = agentUrl()): boolean {
  if (typeof url !== "string" || !url.startsWith(`${agent}/`)) return false;
  return RUN_POLL_AGENT_PATH.test(url.slice(agent.length));
}

/**
 * Next.js's per-request bookkeeping, by `next.span_type` (node_modules/next/dist/server/lib/
 * trace/constants.js): "prepare route module", "resolve page components", "load route module",
 * "resolve segment modules", "build component tree", "start response". They are on Next's
 * default allowlist, so `NEXT_OTEL_VERBOSE` doesn't turn them off — it only adds more. The route
 * spans (`GET /jobs`, `RSC GET …`, `executing api route …`, `render route …`) and the agent
 * fetches are what a trace is read for, and they stay.
 */
export const NEXT_BOOKKEEPING = new Set([
  "RouteModule.prepare",
  "NextNodeServer.findPageComponents",
  "LoadComponents.loadRouteModule",
  "NextNodeServer.getLayoutOrPageModule",
  "NextNodeServer.createComponentTree",
  "NextNodeServer.startResponse",
]);

/** Whether a finished span goes to Logfire. Pure, for the test. */
export function keepSpan(span: { attributes: Attributes }, agent: string = agentUrl()): boolean {
  const a = span.attributes;
  if (NEXT_BOOKKEEPING.has(String(a["next.span_type"] ?? ""))) return false;
  if (isRunPoll(a["http.target"])) return false;
  return !isRunPollFetch(a["http.url"] ?? a["url.full"], agent);
}

/**
 * A poll's trace is never started: its root span (Next's `BaseServer.handleRequest`, which
 * carries `http.target` from the start) isn't sampled, and `ParentBasedSampler` drops everything
 * under it — the route, the fetch, and the trace context the agent would otherwise be sent.
 * Every other request is sampled as before: @vercel/otel's default is always on, and being
 * parent-based changes nothing for a server only browsers call, which send no trace context.
 */
export function pollSampler(): Sampler {
  const root: Sampler = {
    shouldSample: (_context, _traceId, _name, _kind, attributes) => ({
      decision: isRunPoll(attributes["http.target"]) ? SamplingDecision.NOT_RECORD : SamplingDecision.RECORD_AND_SAMPLED,
    }),
    toString: () => "WeraQuietPolls",
  };
  return new ParentBasedSampler({ root });
}

/**
 * The bookkeeping spans are filtered at export rather than refused at the sampler: a span the
 * sampler refuses takes its children with it, and "build component tree" has children. Dropped
 * here, anything under one still arrives, under the route span's trace.
 */
class KeepingExporter implements SpanExporter {
  constructor(private readonly inner: SpanExporter) {}

  export(spans: ReadableSpan[], done: Parameters<SpanExporter["export"]>[1]): void {
    const kept = spans.filter((span) => keepSpan(span));
    if (kept.length === 0) {
      done({ code: 0 }); // ExportResultCode.SUCCESS (@opentelemetry/core, not a direct dependency)
      return;
    }
    this.inner.export(kept, done);
  }

  shutdown(): Promise<void> {
    return this.inner.shutdown();
  }

  forceFlush(): Promise<void> {
    return this.inner.forceFlush?.() ?? Promise.resolve();
  }
}

let registered = false;

export function registerTelemetry(): void {
  const to = destination();
  if (!to) return;
  const demo = (rootFlag("WERA_DEMO_MODE") ?? "true").toLowerCase() !== "false";
  registerOTel({
    serviceName: SERVICE_NAME,
    // The agent's own split (`observability.configure`), so a Logfire query for real data
    // filters both services the same way.
    attributes: { "deployment.environment.name": demo ? "demo" : "real" },
    traceExporter: new KeepingExporter(new OTLPHttpProtoTraceExporter({ url: to.url, headers: { Authorization: to.token } })),
    traceSampler: pollSampler(),
    instrumentationConfig: {
      fetch: {
        // Only the agent gets trace context: it is WERA's own service, and nothing else this
        // server calls should learn WERA's trace ids.
        propagateContextUrls: [agentUrl()],
        // A poll's fetch made outside a poll's trace (none today) is still a poll.
        ignoreUrls: [runPollFetchPattern()],
      },
    },
  });
  registered = true;
}

type RequestInfo = { path: string; method: string };
type ErrorContext = { routerKind: string; routePath: string; routeType: string };

/**
 * A server error Next.js caught: a route handler or a server component that threw. Path and
 * route only — never headers, which carry the agent token's sibling cookies and the person's
 * session — so this stays inside SEC-05's "metadata, not content".
 */
export function reportRequestError(error: unknown, request: RequestInfo, context: ErrorContext): void {
  if (!registered) return;
  const digest = typeof error === "object" && error !== null && "digest" in error ? String(error.digest) : undefined;
  logfire.reportError(`${request.method} ${context.routePath} failed`, error instanceof Error ? error : new Error(String(error)), {
    "http.method": request.method,
    "url.path": request.path.split("?")[0],
    "next.route": context.routePath,
    "next.route_type": context.routeType,
    "next.router": context.routerKind,
    ...(digest ? { "next.error_digest": digest } : {}),
  });
}

/** For route code that handles a failure itself but wants it seen — the format lint, say. */
export function warn(message: string, attributes: Record<string, string | number | boolean>): void {
  if (registered) logfire.warning(message, attributes);
}

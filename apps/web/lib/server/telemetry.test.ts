// What the web server leaves out of Logfire (3 Dec): the run-progress poll and Next.js's
// per-request bookkeeping spans, which were most of wera-web's records. The rule is pure, so the
// cases that must stay — route spans, agent fetches, a run's start and cancel — are pinned here.

import { context, trace } from "@opentelemetry/api";
import { BasicTracerProvider } from "@opentelemetry/sdk-trace-base";
import { describe, expect, it } from "vitest";
import { isRunPoll, isRunPollFetch, keepSpan, pollSampler, runPollFetchPattern } from "./telemetry";

const AGENT = "http://127.0.0.1:8787";
const span = (attributes: Record<string, string>) => ({ attributes });

describe("the run-progress poll", () => {
  it("is this server's GET /api/intake/runs/<id>, with or without a query", () => {
    expect(isRunPoll("/api/intake/runs/run-abc123")).toBe(true);
    expect(isRunPoll("/api/intake/runs/run-abc123?t=1")).toBe(true);
  });

  it("is not the run's start, its cancel, or another route", () => {
    expect(isRunPoll("/api/intake/runs")).toBe(false);
    expect(isRunPoll("/api/intake/runs/run-abc123/cancel")).toBe(false);
    expect(isRunPoll("/jobs")).toBe(false);
    expect(isRunPoll(undefined)).toBe(false);
  });

  it("is the agent's /intake/runs/<id> as a fetch, and only on the agent", () => {
    expect(isRunPollFetch(`${AGENT}/intake/runs/run-abc123`, AGENT)).toBe(true);
    expect(isRunPollFetch(`${AGENT}/intake/runs/run-abc123/cancel`, AGENT)).toBe(false);
    expect(isRunPollFetch(`${AGENT}/jobs`, AGENT)).toBe(false);
    expect(isRunPollFetch("https://example.com/intake/runs/run-abc123", AGENT)).toBe(false);
  });

  it("gives @vercel/otel an ignoreUrls pattern that agrees", () => {
    const pattern = runPollFetchPattern(AGENT);
    expect(pattern.test(`${AGENT}/intake/runs/run-abc123`)).toBe(true);
    expect(pattern.test(`${AGENT}/intake/runs/run-abc123/cancel`)).toBe(false);
    // The dots in the address are literal, not "any character".
    expect(pattern.test("http://127x0x0x1:8787/intake/runs/run-abc123")).toBe(false);
  });
});

describe("keepSpan", () => {
  it.each([
    "RouteModule.prepare",
    "NextNodeServer.findPageComponents",
    "LoadComponents.loadRouteModule",
    "NextNodeServer.getLayoutOrPageModule",
    "NextNodeServer.createComponentTree",
    "NextNodeServer.startResponse",
  ])("drops Next's %s bookkeeping span", (type) => {
    expect(keepSpan(span({ "next.span_type": type }), AGENT)).toBe(false);
  });

  it("drops a poll's route span and its fetch to the agent", () => {
    expect(keepSpan(span({ "next.span_type": "BaseServer.handleRequest", "http.target": "/api/intake/runs/run-1" }), AGENT)).toBe(false);
    expect(keepSpan(span({ "http.url": `${AGENT}/intake/runs/run-1` }), AGENT)).toBe(false);
  });

  it("keeps the route spans and the agent calls a trace is read for", () => {
    expect(keepSpan(span({ "next.span_type": "BaseServer.handleRequest", "http.target": "/jobs" }), AGENT)).toBe(true);
    expect(keepSpan(span({ "next.span_type": "AppRender.getBodyResult" }), AGENT)).toBe(true);
    expect(keepSpan(span({ "next.span_type": "AppRouteRouteHandlers.runHandler" }), AGENT)).toBe(true);
    expect(keepSpan(span({ "http.url": `${AGENT}/jobs?limit=20` }), AGENT)).toBe(true);
    expect(keepSpan(span({ "http.url": `${AGENT}/intake/runs/run-1/cancel` }), AGENT)).toBe(true);
    expect(keepSpan(span({}), AGENT)).toBe(true);
  });
});

describe("pollSampler", () => {
  const tracer = new BasicTracerProvider({ sampler: pollSampler() }).getTracer("test");

  it("never starts a poll's trace, so nothing under it is recorded either", () => {
    const root = tracer.startSpan("GET", { attributes: { "http.method": "GET", "http.target": "/api/intake/runs/run-1" } });
    const child = tracer.startSpan("fetch GET", {}, trace.setSpan(context.active(), root));
    expect(root.isRecording()).toBe(false);
    expect(child.isRecording()).toBe(false);
  });

  it("records every other request and its children", () => {
    const root = tracer.startSpan("GET", { attributes: { "http.method": "GET", "http.target": "/jobs" } });
    const child = tracer.startSpan("fetch GET", {}, trace.setSpan(context.active(), root));
    expect(root.isRecording()).toBe(true);
    expect(child.isRecording()).toBe(true);
  });
});

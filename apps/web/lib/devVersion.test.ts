// SET-08 (23 Nov): the dev handshake between the hot-reloaded app and the agent that doesn't reload.

import { mkdirSync, mkdtempSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { restartHint, RESTART_AGENT } from "./api";
import { agentIsStale } from "./devVersion";
import { codeVersion } from "./server/codeVersion";

describe("agentIsStale", () => {
  const base = { dev: true, web: "abc", agent: "abc", reachable: true };
  it("is quiet when the two match", () => expect(agentIsStale(base)).toBe(false));
  it("warns when they differ, or the agent predates the handshake", () => {
    expect(agentIsStale({ ...base, agent: "def" })).toBe(true);
    expect(agentIsStale({ ...base, agent: undefined })).toBe(true);
  });
  it("never in production, with the agent down, or with no source to compare", () => {
    expect(agentIsStale({ ...base, agent: "def", dev: false })).toBe(false);
    expect(agentIsStale({ ...base, agent: "def", reachable: false })).toBe(false);
    expect(agentIsStale({ ...base, agent: "def", web: null })).toBe(false);
  });
});

describe("codeVersion", () => {
  /** The same tree and stamps as `tests/test_code_version.py`, so the two recipes are held to one answer. */
  function tree(): string {
    const root = mkdtempSync(path.join(tmpdir(), "wera-code-"));
    mkdirSync(path.join(root, "api"));
    mkdirSync(path.join(root, "__pycache__"));
    const files: [string, string][] = [
      ["__init__.py", ""],
      ["main.py", "print('hi')\n"],
      ["api/routes.py", "x = 1\n"],
      ["notes.txt", "not python"],
      ["__pycache__/main.cpython-312.pyc", "bytecode"],
    ];
    for (const [name, text] of files) {
      writeFileSync(path.join(root, name), text);
      utimesSync(path.join(root, name), 1_700_000_000, 1_700_000_000);
    }
    return root;
  }

  it("matches the agent's recipe for the same files", () => expect(codeVersion(tree())).toBe("42e4fc38a87f4592"));

  it("moves when a file changes, and is null with no source", () => {
    const root = tree();
    const before = codeVersion(root);
    writeFileSync(path.join(root, "api/routes.py"), "x = 2  # edited\n");
    expect(codeVersion(root)).not.toBe(before);
    expect(codeVersion(path.join(root, "missing"))).toBeNull();
  });
});

describe("restartHint", () => {
  it("reads a route the agent doesn't have as a restart", () => {
    expect(restartHint("/api/jobs/job-1/description", 404, "HTTP_404")).toBe(RESTART_AGENT);
  });
  it("and a NOT_FOUND from a path an older agent takes for an id", () => {
    expect(restartHint("/api/jobs/previews/read", 404, "NOT_FOUND")).toBe(RESTART_AGENT);
  });
  it("leaves a real not-found alone", () => {
    expect(restartHint("/api/jobs/job-1/read", 404, "NOT_FOUND")).toBeNull();
    expect(restartHint("/api/jobs/previews/read", 409, "NOT_A_PREVIEW")).toBeNull();
  });
});

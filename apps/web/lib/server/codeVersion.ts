import "server-only";

// SET-08 (23 Nov): the dev handshake. `pnpm dev` hot-reloads this app but not the Python agent, so
// after an edit the app can show a button whose route the running agent doesn't have yet (live, 23
// Nov: every "Read the best 10" answered "that job doesn't exist" for an hour). The agent
// fingerprints its source when it starts and `GET /healthz` says it (`wera_agent/code_version.py`);
// this works out the same fingerprint over the same files, by the same recipe byte for byte, and
// the shell shows a banner when they differ. Development only: a production build never looks.

import { createHash } from "node:crypto";
import { readdirSync, statSync } from "node:fs";
import path from "node:path";

/** The agent's package, from the web app's own directory (where `pnpm dev` starts it). */
export function agentSource(): string {
  return process.env.WERA_AGENT_SRC?.trim() || path.resolve(process.cwd(), "../../services/agent/wera_agent");
}

/** sha256 over the sorted lines `relative/path.py:mtime_ns:size`, joined by newlines; 16 hex. Null
 *  when the directory isn't there (an install without the agent's source beside it). */
export function codeVersion(root: string = agentSource()): string | null {
  const entries: string[] = [];
  const walk = (dir: string) => {
    let names: string[];
    try {
      names = readdirSync(dir);
    } catch {
      return;
    }
    for (const name of names) {
      const full = path.join(dir, name);
      let st;
      try {
        st = statSync(full, { bigint: true });
      } catch {
        continue; // removed while walking
      }
      if (st.isDirectory()) {
        if (name !== "__pycache__" && !name.startsWith(".")) walk(full);
      } else if (name.endsWith(".py")) {
        entries.push(`${path.relative(root, full).split(path.sep).join("/")}:${st.mtimeNs}:${st.size}`);
      }
    }
  };
  try {
    if (!statSync(root).isDirectory()) return null;
  } catch {
    return null;
  }
  walk(root);
  // Code-unit order, which is Python's `sorted` for these ASCII paths.
  entries.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  return createHash("sha256").update(entries.join("\n")).digest("hex").slice(0, 16);
}

// A page load walks ~200 files' metadata; two seconds of memory keeps a burst of loads to one walk.
let memo: { at: number; value: string | null } | null = null;

export function cachedCodeVersion(now = Date.now()): string | null {
  if (!memo || now - memo.at > 2000) memo = { at: now, value: codeVersion() };
  return memo.value;
}

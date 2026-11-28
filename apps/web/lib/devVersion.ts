// SET-08 (23 Nov): whether the shell warns that the agent runs older code than the app. Kept apart
// from the hashing (`lib/server/codeVersion.ts`) so the rule is tested on its own.

export const STALE_AGENT = "The agent is running older code than the app. Restart `pnpm dev` to use the latest.";

/** True only in development, with both fingerprints known and different. An agent from before the
 *  handshake sends none, which is a mismatch too: it is older than this app by definition. */
export function agentIsStale(opts: { dev: boolean; web: string | null; agent: string | null | undefined; reachable: boolean }): boolean {
  if (!opts.dev || !opts.reachable || !opts.web) return false;
  return opts.agent !== opts.web;
}

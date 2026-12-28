import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// Phase 3 (20 Dec): the launch look reaches every signed-in screen. These are the old look's container
// classes — the card shadow and card radius (both already flattened to nothing by the Phase 1 tokens), the
// 1px grey-outlined box, and the faded disabled control that read as broken in the beta. A hit is a piece of
// a screen that wasn't brought across. A 1px `border-b`/`border-t` divider is fine; a whole 1px box is not.
export const LEGACY = [/\bshadow-card\b/, /\brounded-card\b/, /\bborder border-line\b/, /\bdisabled:opacity-\d+/];

const ROOT = join(__dirname);

/** Every `file:line` under `app/(shell)/<dir>` (tests aside) holding one of the old look's classes. */
export function legacyHits(dir: string): string[] {
  const hits: string[] = [];
  const walk = (path: string) => {
    for (const name of readdirSync(path)) {
      const full = join(path, name);
      if (statSync(full).isDirectory()) walk(full);
      else if (name.endsWith(".tsx") && !name.includes(".test.")) {
        readFileSync(full, "utf8")
          .split("\n")
          .forEach((line, i) => {
            if (LEGACY.some((re) => re.test(line))) hits.push(`${full.slice(ROOT.length + 1)}:${i + 1}`);
          });
      }
    }
  };
  walk(join(ROOT, dir));
  return hits;
}

describe("the old look is gone from every signed-in screen", () => {
  it.each(["tracker", "settings", "admin", "jobs", "review", "cv", "upskills", "onboarding"])("%s has none of it", (dir) => {
    expect(legacyHits(dir)).toEqual([]);
  });
});

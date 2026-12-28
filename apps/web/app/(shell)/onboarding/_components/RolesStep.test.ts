// 20 Dec (Phase 2, Task 9; Phase 1 minor #10): the sticky Continue bar clears the iPhone's home indicator.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", () => ({ api: { personaSuggestions: () => new Promise(() => {}) } }));

const { RolesStep } = await import("./RolesStep");

describe("RolesStep", () => {
  it("pads its sticky bar by the safe area at the bottom of the screen", () => {
    const html = renderToStaticMarkup(
      createElement(RolesStep, { options: { families: [], industries: [] } as never, field: undefined, saved: [], cvRoles: undefined, onContinue: () => {}, busy: false }),
    );
    expect(html).toContain("pb-[max(0.75rem,env(safe-area-inset-bottom))]");
  });
});

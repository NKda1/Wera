// 20 Dec (Phase 2, Task 9; Phase 3 minor M4): on the dark Learn next card the secondary button's shadow is
// the accent, not the ink edge, which disappears against the night ground.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {}, refresh: () => {} }) }));

const { NextColumn } = await import("./NextColumn");
const adder = { added: new Set<string>(), busy: undefined, asking: undefined, note: "", request: () => {}, confirm: () => {}, cancel: () => {}, save: async () => true } as never;

describe("NextColumn", () => {
  it("gives the add button on the dark card a shadow that shows", () => {
    const html = renderToStaticMarkup(
      createElement(NextColumn, { moves: [{ term: "SQL", askedBy: [], jobs: 9, kind: "skill", nearMisses: 0, outsideField: false, score: 1 }], wins: [], jobs: 20, adder }),
    );
    const button = html.slice(html.lastIndexOf("<button", html.indexOf("I already know")), html.indexOf("I already know"));
    expect(button).toContain("shadow-hard-accent!");
  });
});

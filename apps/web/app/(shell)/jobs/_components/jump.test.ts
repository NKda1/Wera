// UX-03 (23 Nov): fast scrolling on the Jobs board — the keys and when the control shows.

import { describe, expect, it } from "vitest";
import { jumpKey, jumpState, ownsKeys } from "./jump";

/** A stand-in element: its tag, and the selector `closest` would match inside. */
const el = (tagName: string, inside: string | null = null, isContentEditable = false) => ({
  tagName,
  isContentEditable,
  closest: (sel: string) => (inside && sel.split(",").includes(inside) ? {} : null),
});

describe("the Home and End keys", () => {
  it("jump to the top and the bottom from the page or a card's button", () => {
    expect(jumpKey({ key: "Home", target: el("BODY") })).toBe("top");
    expect(jumpKey({ key: "End", target: el("BUTTON") })).toBe("bottom");
    expect(jumpKey({ key: "End", target: null })).toBe("bottom");
    expect(jumpKey({ key: "PageDown", target: el("BODY") })).toBeNull();
  });

  it("leave fields, menus and dialogs to themselves", () => {
    for (const tag of ["INPUT", "TEXTAREA", "SELECT", "input"]) expect(jumpKey({ key: "End", target: el(tag) })).toBeNull();
    expect(jumpKey({ key: "End", target: el("DIV", null, true) })).toBeNull();
    for (const inside of ['[role="menu"]', '[role="listbox"]', '[role="tablist"]', "dialog", '[role="dialog"]', '[role="combobox"]']) {
      expect(ownsKeys(el("BUTTON", inside))).toBe(true);
      expect(jumpKey({ key: "Home", target: el("BUTTON", inside) })).toBeNull();
    }
  });

  it("ignore a key with a modifier, or one something else already handled", () => {
    for (const mod of ["altKey", "ctrlKey", "metaKey", "shiftKey"]) expect(jumpKey({ key: "End", target: el("BODY"), [mod]: true })).toBeNull();
    expect(jumpKey({ key: "End", target: el("BODY"), defaultPrevented: true })).toBeNull();
  });
});

describe("the Top / Bottom control", () => {
  const at = (o: Partial<Parameters<typeof jumpState>[0]> = {}) =>
    jumpState({ total: 40, rendered: 12, scrollY: 900, viewport: 800, pageHeight: 9000, width: 1280, endTop: 5000, scrolling: false, focused: false, ...o });

  it("shows once a long list has been scrolled", () => {
    expect(at().visible).toBe(true);
    expect(at({ scrollY: 100 }).visible).toBe(false);
    expect(at({ total: 12, pageHeight: 1500 }).visible).toBe(false);
    expect(at({ total: 10, pageHeight: 2400 }).visible).toBe(true); // few cards, a long page
    expect(at({ total: 0, focused: true }).visible).toBe(false);
    expect(at({ scrollY: 0, focused: true }).visible).toBe(true);
  });

  it("on a phone, only while scrolling or focused, so it never rests over a card", () => {
    expect(at({ width: 390 }).visible).toBe(false);
    expect(at({ width: 390, scrolling: true }).visible).toBe(true);
    expect(at({ width: 390, focused: true }).visible).toBe(true);
  });

  it("offers Top half a screen down, and Bottom while cards wait to render or the end is below", () => {
    expect(at({ scrollY: 300 }).top).toBe(false);
    expect(at().top).toBe(true);
    expect(at({ rendered: 12, endTop: 400 }).bottom).toBe(true); // cards still held back
    expect(at({ rendered: 40, endTop: 5000 }).bottom).toBe(true);
    expect(at({ rendered: 40, endTop: 400 }).bottom).toBe(false); // at the end already
    expect(at({ rendered: 40, endTop: null }).bottom).toBe(true);
  });
});

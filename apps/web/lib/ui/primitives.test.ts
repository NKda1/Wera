import { describe, expect, it } from "vitest";

import { buttonClass } from "./Button";
import { cardClass } from "./Card";
import { scoreBoxSize } from "./ScoreRing";
import { subScoreFill, weakestOf } from "./SubScoreBar";

// The launch look (19 Dec): 2px ink outlines and hard offset shadows on the primitives every screen uses.
describe("primitives (launch look)", () => {
  it("buttons have an ink outline and a hard shadow, except ghost", () => {
    for (const v of ["primary", "secondary", "dark", "danger"] as const) {
      expect(buttonClass(v)).toMatch(/border-2/);
      expect(buttonClass(v)).toMatch(/shadow-hard\b(?!-)/);
    }
    expect(buttonClass("ghost")).not.toMatch(/shadow-hard/);
  });

  it("buttons press in and drop motion under reduced motion", () => {
    expect(buttonClass()).toMatch(/active:translate-x-1/);
    expect(buttonClass()).toMatch(/active:shadow-none/);
    // Tailwind v4 moves buttons with the `translate` property, which `transform: none` leaves alone.
    expect(buttonClass()).toMatch(/motion-reduce:translate-none/);
    expect(buttonClass()).toMatch(/motion-reduce:hover:translate-none/);
    expect(buttonClass()).toMatch(/motion-reduce:active:translate-none/);
  });

  it("a disabled button stays legible, and a busy one keeps its colour", () => {
    // 19 Dec (beta): a 55% fade read as broken. Disabled is flat and grey at full strength instead,
    // and only when it isn't busy: a busy button is working, not unavailable.
    expect(buttonClass()).not.toMatch(/disabled:opacity/);
    expect(buttonClass()).toMatch(/idle-disabled:bg-line/);
    expect(buttonClass()).toMatch(/idle-disabled:text-ink-2/);
    expect(buttonClass()).toMatch(/disabled:shadow-none/);
  });

  it("card tones pick their shadow", () => {
    expect(cardClass()).toMatch(/shadow-hard-lg\b(?!-)/);
    expect(cardClass("accent")).toMatch(/shadow-hard-lg-accent/);
    expect(cardClass("amber")).toMatch(/shadow-hard-lg-amber/);
    expect(cardClass("focus")).toMatch(/shadow-hard-xl\b(?!-)/);
  });

  it("an amber card is filled amber, not white with an amber shadow", () => {
    // 20 Dec: the Jobs notice added bg-amber-50 on top of the card's bg-surface, and lost (no tailwind-merge).
    expect(cardClass("amber")).toMatch(/\bbg-amber-50\b/);
    expect(cardClass("amber")).not.toMatch(/\bbg-surface\b/);
    expect(cardClass()).toMatch(/\bbg-surface\b/);
  });

  it("the weakest sub-score bar fills amber", () => {
    expect(subScoreFill(false)).toBe("bg-accent");
    expect(subScoreFill(true)).toBe("bg-amber-500");
  });

  it("score boxes are 52px in lists and 84px in detail", () => {
    expect(scoreBoxSize("sm")).toBe("size-[52px]");
    expect(scoreBoxSize("md")).toBe("size-16");
    expect(scoreBoxSize("lg")).toBe("size-[84px]");
  });

  it("names the one weakest sub-score, and none on a tie", () => {
    expect(weakestOf({ core: 8, adjacent: 4, experience: 6 })).toBe("adjacent");
    expect(weakestOf({ core: 4, adjacent: 4, experience: 6 })).toBeNull();
    expect(weakestOf({})).toBeNull();
  });
});

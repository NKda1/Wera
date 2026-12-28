import { describe, expect, it } from "vitest";

import { postState } from "./fullJob";

const brief = { id: "j1", descriptionMd: "Python and SQL…", descriptionClipped: true };
const whole = { id: "j1", descriptionMd: "Python and SQL, and the rest of the post.", descriptionClipped: false };

describe("a card's post (21 Dec, page speed)", () => {
  it("shows a whole post at once", () => {
    expect(postState(whole, undefined, false)).toEqual({ kind: "ready", job: whole });
  });

  it("waits for the whole job when the list held a brief copy", () => {
    expect(postState(brief, undefined, false)).toEqual({ kind: "loading" });
    expect(postState(brief, whole, false)).toEqual({ kind: "ready", job: whole });
  });

  it("says so when the whole job couldn't be loaded, rather than showing the clipped lines as the post", () => {
    expect(postState(brief, undefined, true)).toEqual({ kind: "failed" });
  });

  it("asks for nothing when the job has no post at all", () => {
    expect(postState({ id: "j2", descriptionMd: null, descriptionClipped: false }, undefined, false)).toEqual({ kind: "none" });
  });
});

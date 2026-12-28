import { describe, expect, it } from "vitest";

import { readNote } from "./cvRead";

describe("readNote (20 Dec)", () => {
  it("asks for a careful check only when the rule-based reader read the CV", () => {
    expect(readNote({ readBy: "rules" })).toMatch(/Check every role, date and skill/);
    expect(readNote({ readBy: "model" })).toBeNull();
    expect(readNote(undefined)).toBeNull();
  });
});

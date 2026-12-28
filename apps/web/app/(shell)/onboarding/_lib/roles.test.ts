import { describe, expect, it } from "vitest";

import { studyField } from "@/lib/studyFields";
import type { FamilySuggestion } from "@/lib/types";

import { initialTicks } from "./roles";

const s = (family: FamilySuggestion["family"], fit: FamilySuggestion["fit"]): FamilySuggestion => ({ family, fit, label: family, evidence: [] });

describe("roles you fit: what starts ticked (19 Dec)", () => {
  it("ticks strong and good suggestions and the field's families, in family order", () => {
    expect(initialTicks([s("software", "strong"), s("finance", "stretch")], studyField("computing"), [])).toEqual(["data", "software"]);
    expect(initialTicks([s("finance", "good"), s("legal", "stretch")], undefined, [])).toEqual(["finance"]);
  });

  it("keeps what a returning person saved", () => {
    expect(initialTicks([s("software", "strong")], studyField("computing"), ["legal"])).toEqual(["legal"]);
  });

  it("ticks nothing when nothing points anywhere", () => {
    expect(initialTicks([], studyField("other"), [])).toEqual([]);
  });
});

import { describe, expect, it } from "vitest";
import type { JobPreferences, PersonaOptions } from "@/lib/types";
import { emptyForm, fromPersona, questionErrors, summary, toggle, toPersona, unanswered } from "./persona";

const saved: JobPreferences = {
  families: ["finance", "legal"],
  employmentTypes: ["graduate"],
  seniority: ["graduate", "entry"],
  remote: "no_remote",
  industries: ["financial-services"],
  dealBreakers: ["Sales"],
  countries: ["IE"],
  relocate: false,
  answeredAt: "2026-12-01T09:00:00.000Z",
};

describe("toPersona", () => {
  it("sends nothing for a form left empty", () => {
    const body = toPersona(emptyForm());
    expect(body).toEqual({
      families: [],
      employmentTypes: [],
      seniority: [],
      remote: null,
      industries: [],
      dealBreakers: [],
      countries: [],
      relocate: null,
    });
    expect(unanswered(body)).toBe(true);
  });

  it("round-trips saved answers, without the agent's timestamp", () => {
    const { answeredAt: _answeredAt, ...rest } = saved;
    expect(toPersona(fromPersona(saved))).toEqual(rest);
  });

  it("tidies deal-breakers and countries", () => {
    const body = toPersona({ ...emptyForm(), dealBreakers: [" Sales ", "sales", "Commission  only", ""], countries: ["gb", "GB", "ie"] });
    expect(body.dealBreakers).toEqual(["Sales", "Commission only"]);
    expect(body.countries).toEqual(["GB", "IE"]);
  });

  it("sends each family ticked, once", () => {
    const body = toPersona({ ...emptyForm(), families: ["legal", "finance", "legal"] });
    expect(body.families).toEqual(["legal", "finance"]);
    expect(unanswered(body)).toBe(false);
  });

  it("keeps relocation unanswered unless chosen", () => {
    expect(toPersona({ ...emptyForm(), relocate: "yes" }).relocate).toBe(true);
    expect(toPersona({ ...emptyForm(), relocate: "no" }).relocate).toBe(false);
    expect(unanswered(toPersona({ ...emptyForm(), relocate: "no" }))).toBe(false);
  });
});

describe("fromPersona", () => {
  it("starts empty with nothing saved", () => {
    expect(fromPersona(null)).toEqual(emptyForm());
  });
});

describe("summary", () => {
  const options: PersonaOptions = {
    families: [
      { key: "finance", label: "Finance & banking roles" },
      { key: "legal", label: "Legal roles" },
    ],
    industries: [{ code: "financial-services", label: "Financial services & banking" }],
  };
  const name = (code: string) => ({ IE: "Ireland" })[code] ?? code;

  it("says each answered question in a line, and nothing for none", () => {
    expect(summary(saved, options, name)).toEqual([
      "Finance & banking roles, Legal roles · Graduate, Entry level · graduate scheme",
      "Ireland · On-site or hybrid only · not relocating",
      "Financial services & banking",
      "Not: Sales",
    ]);
    expect(summary(null, options, name)).toEqual([]);
    expect(summary({ ...saved, ...toPersona(emptyForm()) }, options, name)).toEqual([]);
  });
});

describe("questionErrors", () => {
  it("files the agent's errors under the question they belong to", () => {
    expect(questionErrors({ "industries.0": "Not an industry WERA knows: Z", "dealBreakers.3": "Too long", dealBreakers: "later" })).toEqual({
      industries: "Not an industry WERA knows: Z",
      dealBreakers: "Too long",
    });
    expect(questionErrors(undefined)).toEqual({});
  });
});

describe("toggle", () => {
  it("adds and removes", () => {
    expect(toggle(["a"], "b")).toEqual(["a", "b"]);
    expect(toggle(["a", "b"], "a")).toEqual(["b"]);
  });
});

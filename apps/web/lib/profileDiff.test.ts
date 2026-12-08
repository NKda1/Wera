import { describe, expect, it } from "vitest";
import { changedFields, defaultChoices, keptMine, merged, profileInputsChanged } from "./profileDiff";
import type { MasterCV, ProfileProposalResult, SearchProfile } from "./types";

const profile = (o: Partial<SearchProfile> = {}): SearchProfile =>
  ({
    titles: ["Data Analyst"],
    skills: ["SQL", "Excel"],
    locations: ["London"],
    countries: ["GB"],
    remote: "any",
    seniority: ["graduate"],
    exclude: [],
    sites: ["a.example"],
    recency: "21d",
    generatedFromCvVersion: 3,
    ...o,
  }) as unknown as SearchProfile;

const result = (proposed: SearchProfile, diff: ProfileProposalResult["diff"]): ProfileProposalResult => ({ cvVersion: 5, proposed, diff });

const cv = (skills: string[], roles: [string, string][] = [["Analyst", "Bank"]], text = "Built a model"): MasterCV =>
  ({
    skills: skills.map((name) => ({ name })),
    experience: roles.map(([title, org], i) => ({ id: `r${i}`, title, org, start: "2020-01", end: "present", bullets: [{ id: `b${i}`, text, tags: [] }] })),
    projects: [],
  }) as unknown as MasterCV;

describe("the profile diff", () => {
  const current = profile();
  const proposed = profile({ titles: ["Data Analyst", "BI Analyst"], skills: ["Python", "SQL", "Excel"], generatedFromCvVersion: 5 });
  const diff = {
    titles: { added: ["BI Analyst"], removed: [], kept: ["Data Analyst"] },
    skills: { added: ["Python"], removed: [], kept: ["SQL", "Excel"] },
  };

  it("lists the fields that would change and defaults each to the proposal", () => {
    expect(changedFields(result(proposed, diff))).toEqual(["titles", "skills"]);
    expect(defaultChoices(result(proposed, diff))).toEqual({ titles: "new", skills: "new" });
    expect(changedFields(result(proposed, {}))).toEqual([]);
  });

  it("accepts field by field, keeping the proposal's new-first skill order", () => {
    const all = merged(current, result(proposed, diff), defaultChoices(result(proposed, diff)));
    expect(all.skills).toEqual(["Python", "SQL", "Excel"]);
    expect(all.titles).toEqual(["Data Analyst", "BI Analyst"]);
    expect(all.generatedFromCvVersion).toBe(5);
    const some = merged(current, result(proposed, diff), { titles: "mine", skills: "new" });
    expect(some.titles).toEqual(["Data Analyst"]);
    expect(some.skills[0]).toBe("Python");
  });

  it("keeps mine, marked as checked against the new CV", () => {
    const kept = keptMine(current, result(proposed, diff));
    expect(kept.skills).toEqual(current.skills);
    expect(kept.generatedFromCvVersion).toBe(5);
  });
});

describe("what a CV save changed for the profile", () => {
  it("is the skills or the roles, not the lines", () => {
    expect(profileInputsChanged(cv(["SQL"]), cv(["SQL", "Python"]))).toBe(true);
    expect(profileInputsChanged(cv(["SQL"]), cv(["sql"]))).toBe(false);
    expect(profileInputsChanged(cv(["SQL"]), cv(["SQL"], [["Senior Analyst", "Bank"]]))).toBe(true);
    expect(profileInputsChanged(cv(["SQL"]), cv(["SQL"], [["Analyst", "Bank"]], "Built two models"))).toBe(false);
  });
});

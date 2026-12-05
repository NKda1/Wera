// The Job Type QA's form (PRF-07, 1 Dec), kept out of the component so it is tested on its own: what
// each question offers, the form's state, and turning it into the `PUT /persona` body. Every question
// can be skipped, so an empty answer is null or an empty list, never a guess.

import type { EmploymentType, JobPreferences, PersonaOptions, RoleFamily, Seniority } from "@/lib/types";

export type RemotePreference = NonNullable<JobPreferences["remote"]>;
/** What the form sends. `answeredAt` is the agent's to set. */
export type PersonaPayload = Omit<JobPreferences, "answeredAt">;

export const EMPLOYMENT_TYPES: { id: EmploymentType; label: string }[] = [
  { id: "permanent", label: "Permanent" },
  { id: "contract", label: "Contract" },
  { id: "graduate", label: "Graduate scheme" },
  { id: "internship", label: "Internship" },
  { id: "part_time", label: "Part-time" },
];

// The profile's levels, as the profile card words them.
export const SENIORITY_LEVELS: { id: Seniority; label: string }[] = [
  { id: "intern", label: "Intern" },
  { id: "graduate", label: "Graduate" },
  { id: "junior", label: "Junior" },
  { id: "entry", label: "Entry level" },
  { id: "mid", label: "Mid level" },
  { id: "senior", label: "Senior" },
  { id: "lead", label: "Lead / Staff" },
  { id: "principal", label: "Principal" },
];

export const REMOTE_OPTIONS: { id: RemotePreference; label: string }[] = [
  { id: "any", label: "Remote, hybrid or on-site" },
  { id: "remote_only", label: "Remote only" },
  { id: "no_remote", label: "On-site or hybrid only" },
];

export const MAX_DEAL_BREAKERS = 15;

export type PersonaForm = {
  // 4 Dec (M15): several families, ticked like the industries; none ticked means "not sure yet".
  families: RoleFamily[];
  employmentTypes: EmploymentType[];
  seniority: Seniority[];
  remote: RemotePreference | "";
  industries: string[];
  dealBreakers: string[];
  countries: string[];
  relocate: "" | "yes" | "no";
};

export function emptyForm(): PersonaForm {
  return {
    families: [],
    employmentTypes: [],
    seniority: [],
    remote: "",
    industries: [],
    dealBreakers: [],
    countries: [],
    relocate: "",
  };
}

/** The saved answers as the form shows them, or an empty form when there are none. */
export function fromPersona(p: JobPreferences | null | undefined): PersonaForm {
  if (!p) return emptyForm();
  return {
    families: [...(p.families ?? [])],
    employmentTypes: [...p.employmentTypes],
    seniority: [...p.seniority],
    remote: p.remote ?? "",
    industries: [...p.industries],
    dealBreakers: [...p.dealBreakers],
    countries: [...p.countries],
    relocate: p.relocate == null ? "" : p.relocate ? "yes" : "no",
  };
}

/** The form as the `PUT /persona` body. */
export function toPersona(form: PersonaForm): PersonaPayload {
  const seen = new Set<string>();
  const dealBreakers = form.dealBreakers
    .map((t) => t.trim().replace(/\s+/g, " "))
    .filter((t) => t && !seen.has(t.toLowerCase()) && seen.add(t.toLowerCase()))
    .slice(0, MAX_DEAL_BREAKERS);
  return {
    families: [...new Set(form.families)],
    employmentTypes: [...new Set(form.employmentTypes)],
    seniority: [...new Set(form.seniority)],
    remote: form.remote || null,
    industries: [...new Set(form.industries)],
    dealBreakers,
    countries: [...new Set(form.countries.map((c) => c.toUpperCase()))],
    relocate: form.relocate === "" ? null : form.relocate === "yes",
  };
}

/** Whether nothing was answered, so "Continue" has nothing to save. */
export function unanswered(p: PersonaPayload): boolean {
  return (
    !p.families.length &&
    p.remote === null &&
    p.relocate === null &&
    !p.employmentTypes.length &&
    !p.seniority.length &&
    !p.industries.length &&
    !p.dealBreakers.length &&
    !p.countries.length
  );
}

/** The saved answers as short lines, for the Settings card when it is closed. Unanswered questions say nothing. */
export function summary(p: JobPreferences | null, options: PersonaOptions, countryName: (code: string) => string): string[] {
  if (!p) return [];
  const label = <T extends string>(list: { id: T; label: string }[], id: T) => list.find((x) => x.id === id)?.label ?? id;
  const lines: string[] = [];
  // "Legal, Compliance": each family ticked, by its label.
  const families = p.families.map((key) => options.families.find((f) => f.key === key)?.label ?? key);
  const family = families.length ? families.join(", ") : undefined;
  const kinds = p.employmentTypes.map((t) => label(EMPLOYMENT_TYPES, t).toLowerCase());
  const levels = p.seniority.map((s) => label(SENIORITY_LEVELS, s));
  const work = [family, levels.length ? levels.join(", ") : undefined, kinds.length ? kinds.join(", ") : undefined].filter(Boolean);
  if (work.length) lines.push(work.join(" · "));
  const where = [
    p.countries.length ? p.countries.map(countryName).join(", ") : undefined,
    p.remote ? label(REMOTE_OPTIONS, p.remote) : undefined,
    p.relocate == null ? undefined : p.relocate ? "open to relocating" : "not relocating",
  ].filter(Boolean);
  if (where.length) lines.push(where.join(" · "));
  if (p.industries.length) {
    lines.push(p.industries.map((code) => options.industries.find((i) => i.code === code)?.label ?? code).join(", "));
  }
  if (p.dealBreakers.length) lines.push(`Not: ${p.dealBreakers.join(", ")}`);
  return lines;
}

/** The agent's field errors ("industries.0", "dealBreakers.3") by question, first message each. */
export function questionErrors(fields: Record<string, string> | undefined): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [path, message] of Object.entries(fields ?? {})) {
    const key = path.split(".")[0];
    out[key] ??= message;
  }
  return out;
}

/** Adds or removes one value of a multiple-choice question. */
export function toggle<T>(list: T[], value: T): T[] {
  return list.includes(value) ? list.filter((v) => v !== value) : [...list, value];
}

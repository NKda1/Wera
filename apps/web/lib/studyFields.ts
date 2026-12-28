import type { RoleFamily } from "./contracts.gen";

// "What did you study?" on the landing hero and in onboarding's first step (19 Dec). The ids follow the
// agent's degree families (`domain/degrees.FAMILIES`); each pre-ticks the role families a graduate of
// that field most often goes for. Nothing is saved from the landing page: the choice travels in the
// URL (`?field=`) to sign-up, through the confirmation link, and into onboarding.
export type StudyFieldId = "business" | "quantitative" | "computing" | "engineering" | "law" | "life-sciences" | "humanities" | "other";
export type StudyField = { id: StudyFieldId; label: string; families: RoleFamily[] };

export const STUDY_FIELDS: readonly StudyField[] = [
  { id: "business", label: "Business, economics or finance", families: ["finance", "consulting"] },
  { id: "quantitative", label: "Maths, physics or statistics", families: ["quantitative", "data"] },
  { id: "computing", label: "Computer science or IT", families: ["software", "data"] },
  { id: "engineering", label: "Engineering", families: ["engineering"] },
  { id: "law", label: "Law", families: ["legal"] },
  { id: "life-sciences", label: "Life sciences or health", families: ["health"] },
  { id: "humanities", label: "Humanities or social sciences", families: ["marketing", "operations"] },
  { id: "other", label: "Something else", families: [] },
];

/** The field with this id; undefined for anything else, so a hand-typed `?field=` is dropped, not echoed. */
export function studyField(id: string | null | undefined): StudyField | undefined {
  return STUDY_FIELDS.find((f) => f.id === id);
}

/** A sign-in page link (20 Dec): its mode (`signin` is the plain page), the `next` to return to, and the
 *  email and a known study field someone arrived with — so switching between signing in, creating an
 *  account and a sign-in link keeps what they typed on the landing page. */
export function loginHref(mode: "signin" | "create" | "reset" | "link", from: { email?: string; field?: string; next?: string } = {}): string {
  const q = new URLSearchParams();
  if (mode !== "signin") q.set("mode", mode);
  if (from.next) q.set("next", from.next);
  if (from.email?.trim()) q.set("email", from.email.trim());
  const known = studyField(from.field);
  if (known) q.set("field", known.id);
  return `/login?${q}`;
}

/** Where a new account's confirmation link lands: onboarding, with the field when it is a known one. */
export function onboardingNext(field: string | null | undefined): string {
  const known = studyField(field);
  return known ? `/onboarding?field=${known.id}` : "/onboarding";
}

/** Onboarding's field: the link's (`?field=`), else the one kept on the account at sign-up
 *  (`user_metadata.study_field`, needed because WERA's confirmation email links to /onboarding itself).
 *  Either is only a starting pick, and only a known one is used. */
export function onboardingField(fromLink: unknown, fromAccount: unknown): StudyFieldId | undefined {
  const pick = (v: unknown) => (typeof v === "string" ? studyField(v)?.id : undefined);
  return pick(fromLink) ?? pick(fromAccount);
}

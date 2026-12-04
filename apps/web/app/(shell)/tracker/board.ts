// The tracker's rules, apart from the screen (TRK-01/02/04, 23 Nov): which column a card sits in,
// what a drop on a column means, what's due this week, and the list view's sort. A drag and the
// card's "Move to…" menu both go through `moveTargets`, so the keyboard path can do exactly what a
// drop can, and nothing a drop can't.

import { ALLOWED, STATUS_LABEL } from "@/lib/applications";
import type { ApplicationListItem, ApplicationStatus } from "@/lib/types";

export type ColumnId = "review" | "approved" | "submitted" | "interview" | "offer";

/** The active pipeline. Drafting is folded into To review (a badge on the card); Closed is the
 *  collapsed row under the board. */
export const COLUMNS: { id: ColumnId; title: string; statuses: ApplicationStatus[] }[] = [
  { id: "review", title: "To review", statuses: ["drafting", "changes_requested", "ready_for_review"] },
  { id: "approved", title: "Approved", statuses: ["approved"] },
  { id: "submitted", title: "Submitted", statuses: ["submitted"] },
  { id: "interview", title: "Interview", statuses: ["interview"] },
  { id: "offer", title: "Offer", statuses: ["offer"] },
];
export const CLOSED: ApplicationStatus[] = ["rejected", "withdrawn"];
export type DropZone = ColumnId | "closed";

/** What a column means as a destination. To review is never one: packs arrive there by drafting. */
const ZONE_STATUS: Record<ColumnId, ApplicationStatus> = {
  review: "ready_for_review",
  approved: "approved",
  submitted: "submitted",
  interview: "interview",
  offer: "offer",
};

export const zoneOf = (status: ApplicationStatus): DropZone | null =>
  CLOSED.includes(status) ? "closed" : (COLUMNS.find((c) => c.statuses.includes(status))?.id ?? null);

/** Where a card can go from here: §7.2's tracker moves, plus Gate 2's approval for a pack waiting
 *  for review (a person's action, as on the Review screen; the board asks before it approves). */
export function moveTargets(status: ApplicationStatus): ApplicationStatus[] {
  return status === "ready_for_review" ? ["approved", ...ALLOWED[status]] : ALLOWED[status];
}

const lower = (s: ApplicationStatus) => STATUS_LABEL[s].toLowerCase();

/** Why a card can't go there, in the person's terms. */
export function whyNot(from: ApplicationStatus, zone: DropZone): string {
  if (from === "drafting" || from === "changes_requested") return "It's still drafting. When the pack is ready, review it, then approve it.";
  if (CLOSED.includes(from)) return "A closed application stays closed. Add a note if you hear back.";
  if (zone === "review") return "Nothing moves back to review: packs arrive there when WERA has drafted them.";
  if (zone === "closed") return "It hasn't been sent yet. To drop it, use Discard in the card's menu.";
  const to = ZONE_STATUS[zone];
  const order: ApplicationStatus[] = ["ready_for_review", "approved", "submitted", "interview", "offer"];
  if (order.indexOf(to) < order.indexOf(from)) return `It can't move back to ${lower(to)}.`;
  if (from === "ready_for_review") return "Approve the pack first: drop it on Approved, or open it to review.";
  if (from === "approved") return "Mark it submitted first, once you've applied on the employer's site.";
  if (from === "submitted") return "Move it to Interview first.";
  return `It can't move from ${lower(from)} to ${lower(to)}.`;
}

export type Drop =
  | { kind: "same" }
  | { kind: "illegal"; reason: string }
  | { kind: "move"; to: ApplicationStatus }
  /** Closed takes two statuses; the person says which. */
  | { kind: "close"; options: ApplicationStatus[] };

/** What dropping a card in `zone` does: the same moves as the card's menu (`moveTargets`). */
export function dropOn(from: ApplicationStatus, zone: DropZone): Drop {
  if (zoneOf(from) === zone) return { kind: "same" };
  const targets = moveTargets(from);
  if (zone === "closed") {
    const options = targets.filter((s) => CLOSED.includes(s));
    if (!options.length) return { kind: "illegal", reason: whyNot(from, zone) };
    return options.length === 1 ? { kind: "move", to: options[0] } : { kind: "close", options };
  }
  const to = ZONE_STATUS[zone];
  return targets.includes(to) ? { kind: "move", to } : { kind: "illegal", reason: whyNot(from, zone) };
}

// ---- dates ----

const DAY = 86_400_000;

/** Midnight, local time, of the day `t` falls in. */
export const startOfDay = (t: number) => {
  const d = new Date(t);
  d.setHours(0, 0, 0, 0);
  return d.getTime();
};

/** Calendar days from today to `iso`'s day: 0 today, 1 tomorrow, -2 two days ago. */
export const daysFrom = (iso: string, now: number) => Math.round((startOfDay(new Date(iso).getTime()) - startOfDay(now)) / DAY);

/** "today", "tomorrow", "in 3 days", "yesterday", "2 days ago". */
export function relDay(days: number): string {
  if (days === 0) return "today";
  if (days === 1) return "tomorrow";
  if (days === -1) return "yesterday";
  return days > 0 ? `in ${days} days` : `${-days} days ago`;
}

/** A follow-up matters while the application is out and unanswered. */
export const followsUp = (s: ApplicationStatus) => s === "submitted" || s === "interview";
/** An interview date can be set once the application is out. */
export const interviews = (s: ApplicationStatus) => s === "submitted" || s === "interview" || s === "offer";

export const isOverdue = (app: Pick<ApplicationListItem, "status" | "followUpAt">, now: number) =>
  !!app.followUpAt && followsUp(app.status) && daysFrom(app.followUpAt, now) < 0;

export type DueItem = { app: ApplicationListItem; kind: "follow-up" | "interview"; at: string; days: number; overdue: boolean };

/** The "Due this week" strip: follow-ups due in the next seven days (today included) or already
 *  overdue, and interviews from today to seven days on. Soonest first; an overdue follow-up first
 *  of all, since it is the one already late. */
export function dueThisWeek(apps: ApplicationListItem[], now: number): DueItem[] {
  const out: DueItem[] = [];
  for (const app of apps) {
    if (app.followUpAt && followsUp(app.status)) {
      const days = daysFrom(app.followUpAt, now);
      if (days <= 6) out.push({ app, kind: "follow-up", at: app.followUpAt, days, overdue: days < 0 });
    }
    if (app.interviewAt && interviews(app.status)) {
      const days = daysFrom(app.interviewAt, now);
      if (days >= 0 && days <= 6) out.push({ app, kind: "interview", at: app.interviewAt, days, overdue: false });
    }
  }
  return out.sort((a, b) => new Date(a.at).getTime() - new Date(b.at).getTime());
}

/** `<input type="date">`'s value for a timestamp, in local time. */
export function dateInput(iso: string | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/** `<input type="time">`'s value for a timestamp, in local time. */
export function timeInput(iso: string | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getHours())}:${p(d.getMinutes())}`;
}

/** A day picked (and an optional time) as the timestamp the agent keeps. A day alone is 09:00
 *  local, as the follow-up always was, so it never slips to the day before in UTC. */
export function fromInputs(date: string, time = ""): string | null {
  if (!date) return null;
  const at = new Date(`${date}T${time || "09:00"}:00`);
  return Number.isNaN(at.getTime()) ? null : at.toISOString();
}

// ---- the list view ----

export type SortKey = "company" | "role" | "fit" | "ats" | "status" | "applied" | "followUp" | "interview";
export type Sort = { key: SortKey; dir: "asc" | "desc" };

const PIPELINE: ApplicationStatus[] = [
  "drafting",
  "changes_requested",
  "ready_for_review",
  "approved",
  "submitted",
  "interview",
  "offer",
  "rejected",
  "withdrawn",
  "discarded",
];

const value = (a: ApplicationListItem, key: SortKey): string | number | undefined => {
  switch (key) {
    case "company":
      return a.job.company.toLowerCase();
    case "role":
      return a.job.title.toLowerCase();
    case "fit":
      return a.job.fitTotal;
    case "ats":
      // 3 Dec: a report that counted no keywords has no coverage to rank, only an arithmetic 0.
      return a.coverageUnmeasured ? undefined : (a.coverage ?? undefined);
    case "status":
      return PIPELINE.indexOf(a.status);
    case "applied":
      return a.submittedAt ? new Date(a.submittedAt).getTime() : undefined;
    case "followUp":
      return a.followUpAt && followsUp(a.status) ? new Date(a.followUpAt).getTime() : undefined;
    case "interview":
      return a.interviewAt ? new Date(a.interviewAt).getTime() : undefined;
  }
};

/** Sorted by one column; a row with nothing in it goes last either way. */
export function sortRows(apps: ApplicationListItem[], sort: Sort): ApplicationListItem[] {
  const sign = sort.dir === "asc" ? 1 : -1;
  return [...apps].sort((a, b) => {
    const x = value(a, sort.key);
    const y = value(b, sort.key);
    if (x === undefined || y === undefined) return x === y ? 0 : x === undefined ? 1 : -1;
    return (x < y ? -1 : x > y ? 1 : 0) * sign;
  });
}

/** The order a column header sorts by first: numbers and dates that matter most at the top. */
export const firstDir = (key: SortKey): Sort["dir"] => (key === "fit" || key === "ats" ? "desc" : "asc");

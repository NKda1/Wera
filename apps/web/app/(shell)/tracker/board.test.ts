import { describe, expect, it } from "vitest";
import { ALLOWED } from "@/lib/applications";
import type { ApplicationListItem, ApplicationStatus } from "@/lib/types";
import { COLUMNS, dateInput, daysFrom, dropOn, dueThisWeek, fromInputs, isOverdue, moveTargets, relDay, sortRows, zoneOf } from "./board";

const NOW = new Date(2026, 10, 23, 12, 0).getTime(); // Mon 23 Nov 2026, noon local
const day = (offset: number, hour = 9) => new Date(2026, 10, 23 + offset, hour, 0).toISOString();

let n = 0;
function app(status: ApplicationStatus, extra: Partial<ApplicationListItem> = {}, job: Partial<ApplicationListItem["job"]> = {}): ApplicationListItem {
  n += 1;
  return {
    id: `app-${n}`,
    jobId: `job-${n}`,
    status,
    createdAt: day(-10),
    job: { id: `job-${n}`, title: `Role ${n}`, company: `Company ${n}`, location: { city: "London", country: "GB" }, fitTotal: 5, employerNamed: true, ...job },
    ...extra,
  } as ApplicationListItem;
}

describe("columns", () => {
  it("fold drafting into To review and put every active status in one column", () => {
    expect(COLUMNS.map((c) => c.title)).toEqual(["To review", "Approved", "Submitted", "Interview", "Offer"]);
    expect(zoneOf("drafting")).toBe("review");
    expect(zoneOf("changes_requested")).toBe("review");
    expect(zoneOf("rejected")).toBe("closed");
    expect(zoneOf("withdrawn")).toBe("closed");
  });
});

describe("the transition rules a drop follows", () => {
  it("moves along §7.2, one step at a time", () => {
    expect(dropOn("ready_for_review", "approved")).toEqual({ kind: "move", to: "approved" });
    expect(dropOn("approved", "submitted")).toEqual({ kind: "move", to: "submitted" });
    expect(dropOn("submitted", "interview")).toEqual({ kind: "move", to: "interview" });
    expect(dropOn("interview", "offer")).toEqual({ kind: "move", to: "offer" });
  });

  it("does nothing on the column it came from", () => {
    expect(dropOn("drafting", "review")).toEqual({ kind: "same" });
    expect(dropOn("submitted", "submitted")).toEqual({ kind: "same" });
  });

  it("asks which way it closed when both are allowed, and goes straight there when one is", () => {
    expect(dropOn("submitted", "closed")).toEqual({ kind: "close", options: ["rejected", "withdrawn"] });
    expect(dropOn("offer", "closed")).toEqual({ kind: "move", to: "withdrawn" });
  });

  it("refuses the rest, and says why", () => {
    const why = (from: ApplicationStatus, zone: Parameters<typeof dropOn>[1]) => {
      const d = dropOn(from, zone);
      return d.kind === "illegal" ? d.reason : `allowed: ${d.kind}`;
    };
    expect(why("drafting", "approved")).toMatch(/still drafting/);
    expect(why("ready_for_review", "submitted")).toMatch(/Approve the pack first/);
    expect(why("approved", "interview")).toMatch(/Mark it submitted first/);
    expect(why("submitted", "offer")).toMatch(/Interview first/);
    expect(why("interview", "approved")).toMatch(/can't move back to approved/);
    expect(why("approved", "review")).toMatch(/Nothing moves back to review/);
    expect(why("approved", "closed")).toMatch(/Discard in the card's menu/);
    expect(why("rejected", "offer")).toMatch(/stays closed/);
  });

  it("allows by drag exactly what the Move menu offers", () => {
    const zones = [...COLUMNS.map((c) => c.id), "closed"] as const;
    for (const from of Object.keys(ALLOWED) as ApplicationStatus[]) {
      for (const zone of zones) {
        const d = dropOn(from, zone);
        if (d.kind === "move") expect(moveTargets(from)).toContain(d.to);
        if (d.kind === "close") for (const s of d.options) expect(moveTargets(from)).toContain(s);
      }
    }
    // The Move menu's approval is Gate 2's; nothing else is added to §7.2's moves.
    expect(moveTargets("ready_for_review")).toEqual(["approved", "discarded"]);
    expect(moveTargets("approved")).toEqual(ALLOWED.approved);
  });
});

describe("Due this week", () => {
  it("lists overdue and coming follow-ups and this week's interviews, soonest first", () => {
    const late = app("submitted", { followUpAt: day(-2) });
    const soon = app("submitted", { followUpAt: day(4) });
    const later = app("submitted", { followUpAt: day(9) });
    const talk = app("interview", { interviewAt: day(1, 14), followUpAt: day(6) });
    const past = app("interview", { interviewAt: day(-1, 14) });
    const done = app("rejected", { followUpAt: day(1) });
    const items = dueThisWeek([late, soon, later, talk, past, done], NOW);
    expect(items.map((i) => [i.app.id, i.kind, i.days])).toEqual([
      [late.id, "follow-up", -2],
      [talk.id, "interview", 1],
      [soon.id, "follow-up", 4],
      [talk.id, "follow-up", 6],
    ]);
    expect(items[0].overdue).toBe(true);
    expect(items.slice(1).every((i) => !i.overdue)).toBe(true);
  });

  it("counts a follow-up due today as due, not overdue, whatever the hour", () => {
    const today = app("submitted", { followUpAt: day(0, 9) });
    expect(isOverdue(today, NOW)).toBe(false);
    expect(dueThisWeek([today], NOW)[0]).toMatchObject({ days: 0, overdue: false });
    expect(isOverdue(app("submitted", { followUpAt: day(-1, 23) }), NOW)).toBe(true);
    // An approved pack has no follow-up to be late on.
    expect(isOverdue(app("approved", { followUpAt: day(-3) }), NOW)).toBe(false);
  });

  it("says days the way people do", () => {
    expect([0, 1, -1, 3, -4].map(relDay)).toEqual(["today", "tomorrow", "yesterday", "in 3 days", "4 days ago"]);
    expect(daysFrom(day(2, 23), NOW)).toBe(2);
  });
});

describe("dates from the inputs", () => {
  it("a picked day is 09:00 local and reads back as the same day", () => {
    const iso = fromInputs("2026-11-20")!;
    expect(new Date(iso).getHours()).toBe(9);
    expect(dateInput(iso)).toBe("2026-11-20");
    expect(new Date(fromInputs("2026-11-26", "14:30")!).getMinutes()).toBe(30);
    expect(fromInputs("")).toBeNull();
  });
});

describe("the list view's sort", () => {
  it("sorts by a column, with empty cells last both ways", () => {
    const a = app("submitted", { submittedAt: day(-5), coverage: 0.8 }, { company: "Birch", fitTotal: 7 });
    const b = app("ready_for_review", { coverage: 0.6 }, { company: "alder", fitTotal: 8 });
    const c = app("interview", { submittedAt: day(-9) }, { company: "Cedar", fitTotal: 6 });
    const ids = (rows: ApplicationListItem[]) => rows.map((r) => r.job.company);
    expect(ids(sortRows([a, b, c], { key: "company", dir: "asc" }))).toEqual(["alder", "Birch", "Cedar"]);
    expect(ids(sortRows([a, b, c], { key: "fit", dir: "desc" }))).toEqual(["alder", "Birch", "Cedar"]);
    expect(ids(sortRows([a, b, c], { key: "applied", dir: "asc" }))).toEqual(["Cedar", "Birch", "alder"]);
    expect(ids(sortRows([a, b, c], { key: "applied", dir: "desc" }))).toEqual(["Birch", "Cedar", "alder"]);
    expect(ids(sortRows([a, b, c], { key: "ats", dir: "desc" }))).toEqual(["Birch", "alder", "Cedar"]);
    expect(ids(sortRows([a, b, c], { key: "status", dir: "asc" }))).toEqual(["alder", "Birch", "Cedar"]);
  });

  it("puts a pack whose ATS report counted no keywords with the empty cells, not at 0% (3 Dec)", () => {
    const a = app("ready_for_review", { coverage: 0.1 }, { company: "Birch" });
    const b = app("ready_for_review", { coverage: 0, coverageUnmeasured: "Not measured: the post names no keywords." }, { company: "Dentons" });
    const ids = (rows: ApplicationListItem[]) => rows.map((r) => r.job.company);
    expect(ids(sortRows([b, a], { key: "ats", dir: "asc" }))).toEqual(["Birch", "Dentons"]);
    expect(ids(sortRows([b, a], { key: "ats", dir: "desc" }))).toEqual(["Birch", "Dentons"]);
  });
});

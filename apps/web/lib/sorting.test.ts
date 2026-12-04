import { describe, expect, it } from "vitest";
import { isApplicationSortKey, isJobSortKey, sortApplications, sortJobs } from "./sorting";

// 4 Dec (M14): server order is best match, so the ids here are listed in that order.
const job = (id: string, extra: { postedAt?: string; firstSeen?: string; closesAt?: string; company?: string } = {}) => ({
  id,
  company: extra.company ?? "Acme",
  firstSeen: extra.firstSeen ?? "2026-12-01T08:00:00Z",
  postedAt: extra.postedAt,
  closesAt: extra.closesAt,
});

const ids = (xs: { id: string }[]) => xs.map((x) => x.id);

describe("sortJobs (M14)", () => {
  const jobs = [
    job("a", { postedAt: "2026-11-20", firstSeen: "2026-12-01T08:00:00Z", company: "zeta" }),
    job("b", { firstSeen: "2026-12-03T09:00:00Z", company: "Alpha" }),
    job("c", { postedAt: "2026-12-02", firstSeen: "2026-12-02T08:00:00Z", closesAt: "2026-12-20", company: "beta" }),
    job("d", { postedAt: "2026-11-01", firstSeen: "2026-12-03T08:00:00Z", company: "alpha" }),
    job("e", { firstSeen: "2026-11-30T08:00:00Z", closesAt: "2026-12-10", company: "Gamma" }),
  ];
  const today = "2026-12-04";

  it("keeps the server's best-match order, and never touches the list it was given", () => {
    const before = ids(jobs);
    expect(ids(sortJobs(jobs, "match"))).toEqual(before);
    sortJobs(jobs, "company");
    expect(ids(jobs)).toEqual(before);
  });

  it("puts the newest posted first and the undated last, in match order", () => {
    expect(ids(sortJobs(jobs, "newest"))).toEqual(["c", "a", "d", "b", "e"]);
  });

  it("puts the most recently found first, by when WERA first saw it", () => {
    expect(ids(sortJobs(jobs, "found"))).toEqual(["b", "d", "c", "a", "e"]);
  });

  it("puts the soonest closing date first, then the oldest posted, then the rest", () => {
    expect(ids(sortJobs(jobs, "closing", today))).toEqual(["e", "c", "d", "a", "b"]);
    // A closing date gone by is no longer soon.
    expect(ids(sortJobs(jobs, "closing", "2026-12-15"))).toEqual(["c", "d", "a", "b", "e"]);
  });

  it("sorts by company A–Z, ignoring case, ties in match order", () => {
    expect(ids(sortJobs(jobs, "company"))).toEqual(["b", "d", "c", "e", "a"]);
  });

  it("knows its keys", () => {
    expect(isJobSortKey("closing")).toBe(true);
    expect(isJobSortKey("urgency")).toBe(false);
  });
});

describe("sortApplications (M14)", () => {
  const app = (id: string, fitTotal: number, createdAt: string, company: string, coverage?: number) => ({
    id,
    createdAt,
    coverage,
    job: { fitTotal, company },
  });
  const apps = [
    app("a", 6.5, "2026-12-01T10:00:00Z", "Monzo", 0.62),
    app("b", 8.1, "2026-11-30T10:00:00Z", "deliveroo"),
    app("c", 7.2, "2026-12-03T10:00:00Z", "Arm", 0.81),
    app("d", 8.1, "2026-12-02T10:00:00Z", "Wise", 0.4),
  ];

  it("best match first, ties in the order they came", () => {
    expect(ids(sortApplications(apps, "match"))).toEqual(["b", "d", "c", "a"]);
  });

  it("highest ATS coverage first, unmeasured last", () => {
    expect(ids(sortApplications(apps, "ats"))).toEqual(["c", "a", "d", "b"]);
  });

  it("newest drafted first", () => {
    expect(ids(sortApplications(apps, "newest"))).toEqual(["c", "d", "a", "b"]);
  });

  it("company A–Z, ignoring case", () => {
    expect(ids(sortApplications(apps, "company"))).toEqual(["c", "b", "a", "d"]);
  });

  it("knows its keys", () => {
    expect(isApplicationSortKey("ats")).toBe(true);
    expect(isApplicationSortKey("closing")).toBe(false);
  });
});

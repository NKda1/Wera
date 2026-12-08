// 4 Dec (M9/M11): the CV strength card — its arithmetic, how it draws, and that Add and "I have this"
// write into the editor's draft without losing what is unsaved.

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { CvStrength, MasterCV } from "@/lib/types";
import { draftWithLine, draftWithSkill, gapOf, inDraft, reasonText, reviewAction, reviewWritten, StrengthBody, trendOf, trendText, weakestOf } from "./StrengthCard";

const cv = {
  version: 4,
  person: { name: "A", location: "London", links: [] },
  skills: [{ name: "Python", aliases: ["py"] }],
  experience: [{ id: "exp-a", title: "Analyst", org: "Northwind", start: "2024-01", end: "present", bullets: [{ id: "exp-a-01", text: "Built models.", tags: ["x"] }] }],
  projects: [],
  education: [],
} as unknown as MasterCV;

const strength = (o: Partial<CvStrength> = {}): CvStrength => ({
  version: "abc",
  cvVersion: 4,
  windowDays: 60,
  jobs: 212,
  score: 6.4,
  strongAt: 6.5,
  strongShare: 0.38,
  parts: [
    { part: "core", label: "Core skills", score: 7, weakest: false },
    { part: "adjacent", label: "Adjacent skills", score: 6.1, weakest: false },
    { part: "experience", label: "Experience", score: 5.1, weakest: true },
    { part: "eligibility", label: "Eligibility", score: 8, weakest: false },
  ],
  searches: [{ title: "AI Engineer", jobs: 120, score: 6.8, strongShare: 0.45, bestJobId: "j1", bestJobTitle: "Senior AI Engineer", bestScore: 8.9 }],
  gaps: [
    { term: "Excel", jobs: 40, status: "quick_win" },
    { term: "Kafka", jobs: 31, status: "missing" },
    { term: "PY", jobs: 12, status: "quick_win" },
  ],
  previousScore: 5.8,
  previousCvVersion: 3,
  reviewStale: false,
  staleJobs: 0,
  fromPrevious: false,
  rescoring: false,
  reasons: [
    { kind: "years", label: "3+ years of experience", jobs: 41 },
    { kind: "right_to_work", label: "The right to work, with no visa sponsorship", jobs: 30 },
  ],
  ...o,
});

const render = (s: CvStrength | null, o: { draft?: MasterCV; failed?: string } = {}) =>
  renderToStaticMarkup(
    createElement(StrengthBody, { strength: s, failed: o.failed, draft: o.draft ?? cv, onReview: () => {}, onAdd: () => {}, onHave: () => {}, now: new Date("2026-12-04T12:00:00Z") }),
  );
const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&#x27;|&apos;/g, "'");

describe("the arithmetic", () => {
  it("the trend: up, down or level against the previous version, none without one", () => {
    expect(trendOf(strength())).toEqual({ dir: "up", delta: 0.6, version: 3 });
    expect(trendText(trendOf(strength())!)).toBe("▲ 0.6 since version 3");
    expect(trendText(trendOf(strength({ previousScore: 7 }))!)).toBe("▼ 0.6 since version 3");
    expect(trendText(trendOf(strength({ previousScore: 6.4 }))!)).toBe("Level with version 3");
    expect(trendOf(strength({ previousScore: undefined, previousCvVersion: undefined }))).toBeNull();
  });

  it("the review's button: write with none, rewrite when stale, none when current", () => {
    const review = { text: "x", version: "abc", model: "GPT-6 Luna", createdAt: "2026-12-04T11:00:00Z", fixes: [] };
    expect(reviewAction(strength())).toBe("write");
    expect(reviewAction(strength({ review, reviewStale: true }))).toBe("rewrite");
    expect(reviewAction(strength({ review }))).toBeNull();
    expect(weakestOf(strength())?.label).toBe("Experience");
  });

  it("6 Dec (M24/M25): when the review was written (never by which model), a counted reason, a fix's gap", () => {
    const review = { text: "x", version: "abc", model: "GPT-6 Luna", createdAt: "2026-12-04T10:00:00Z", fixes: [] };
    const now = new Date("2026-12-04T12:00:00Z");
    expect(reviewWritten(strength({ review }), now)).toBe("Written 2 hours ago");
    expect(reviewWritten(strength({ review, reviewStale: true }), now)).toBe("Written for older numbers · 2 hours ago");
    expect(reasonText({ kind: "years", label: "3+ years of experience", jobs: 41 }, 179)).toBe("3+ years of experience: 41 of 179 jobs");
    expect(gapOf(strength(), "kafka")?.status).toBe("missing");
    expect(gapOf(strength(), "Rust")).toBeUndefined();
    expect(gapOf(strength(), undefined)).toBeUndefined();
  });

  it("Add puts the skill on the end of the draft as the skills editor does, and keeps unsaved edits", () => {
    const edited = { ...cv, person: { ...cv.person, headline: "Typed, not saved" } } as MasterCV;
    const next = draftWithSkill(edited, " Excel ");
    expect(next.skills).toEqual([{ name: "Python", aliases: ["py"] }, { name: "Excel", level: "proficient" }]);
    expect(next.person.headline).toBe("Typed, not saved");
    expect(draftWithSkill(edited, "PY")).toBe(edited); // an alias the list has: nothing new
    expect(inDraft(next, "excel")).toBe(true);
  });

  it("I have this puts the skill and the edited line under the chosen role, with the editor's next id", () => {
    const next = draftWithLine(cv, "Kafka", " Streamed events with Kafka. ", "exp-a");
    expect(next.skills.map((s) => s.name)).toEqual(["Python", "Kafka"]);
    expect(next.experience[0].bullets.at(-1)).toEqual({ id: "exp-a-02", text: "Streamed events with Kafka.", tags: [] });
    expect(cv.experience[0].bullets).toHaveLength(1);
  });
});

describe("the card", () => {
  it("at a glance: the score, the strong share, the trend, the weakest part, the searches and the gaps", () => {
    const t = text(render(strength()));
    expect(t).toContain("6.4/ 10across 212 jobs");
    expect(t).toContain("38% strong matches (fit 6.5 or more)");
    expect(t).toContain("▲ 0.6 since version 3");
    expect(t).toContain("Weakest: Experience 5.1");
    expect(t).toContain("AI Engineer");
    expect(t).toContain("Senior AI Engineer · 8.9");
    expect(t).toContain("See all in Upskills");
    expect(t).toContain("Write the review");
  });

  it("a quick win has Add, a gap has I have this, and one the draft lists shows as added", () => {
    const html = render(strength());
    expect(html).toContain('aria-label="Add Excel to my skills"');
    expect(text(html)).toContain("I have this: Kafka");
    expect(html).not.toContain('aria-label="Add PY to my skills"'); // "py" is an alias on the draft
    expect(text(html)).toContain("Added");
    expect(render(strength(), { draft: draftWithSkill(cv, "Excel") })).not.toContain('aria-label="Add Excel to my skills"');
  });

  it("a review kept from before (text only): shown as it was, when it was written, and Rewrite when stale", () => {
    const review = { text: "Your CV is short on experience.", version: "old", model: "GPT-6 Luna", createdAt: "2026-12-04T11:00:00Z", fixes: [] };
    const stale = text(render(strength({ review, reviewStale: true })));
    expect(stale).toContain("Your CV is short on experience.");
    expect(stale).toContain("Written for older numbers · 1 hour ago");
    expect(stale).not.toContain("GPT-6 Luna"); // 6 Dec (M24): the model is telemetry, never shown
    expect(stale).toContain("Rewrite");
    expect(text(render(strength({ review })))).not.toContain("Rewrite");
  });

  it("6 Dec (M25): the diagnosis, the numbered fixes with their area, reason and action, and a fix's gap action", () => {
    const review = {
      text: "joined",
      version: "abc",
      model: "GPT-6 Luna",
      createdAt: "2026-12-04T11:00:00Z",
      diagnosis: "Your CV averages 6.4 out of 10, held back most by Experience at 5.1.",
      fixes: [
        { area: "Experience", reason: "41 of 212 jobs ask for 3+ years of experience.", action: "Put the dates and scope of your Northwind role first." },
        { area: "Skills", reason: "Kafka is asked by 31 jobs.", action: "If you have used Kafka, add it to your skills.", term: "kafka" },
      ],
    };
    const html = render(strength({ review }));
    const t = text(html);
    expect(t).toContain("Your CV averages 6.4 out of 10, held back most by Experience at 5.1.");
    expect(html).toMatch(/<ol[^>]*>.*Experience.*41 of 212 jobs ask for 3\+ years of experience\..*Put the dates and scope of your Northwind role first\..*<\/ol>/s);
    expect(t).toContain("If you have used Kafka, add it to your skills.");
    expect(t.match(/I have this: Kafka/g)).toHaveLength(2); // on the fix, and in the gaps list
    expect(t).not.toContain("joined"); // the text is for older readers
    expect(t).toContain("Written 1 hour ago");
    expect(t).not.toContain("GPT-6 Luna");
  });

  it("6 Dec (M25): the counted reasons sit under the parts, small", () => {
    const t = text(render(strength()));
    expect(t).toContain("What WERA counted in these jobs");
    expect(t).toContain("3+ years of experience: 41 of 212 jobs");
    expect(t).toContain("The right to work, with no visa sponsorship: 30 of 212 jobs");
    expect(text(render(strength({ reasons: [] })))).not.toContain("What WERA counted");
  });

  it("no jobs yet says what to do; a failure says so; loading is a skeleton", () => {
    expect(text(render(strength({ jobs: 0, score: undefined, parts: [], searches: [], gaps: [] })))).toContain(
      "Run a search and WERA will review your CV against what it finds.",
    );
    expect(text(render(null, { failed: "The agent isn't running." }))).toContain("isn't available right now: The agent isn't running.");
    expect(render(null)).not.toContain("CV strength");
  });
});

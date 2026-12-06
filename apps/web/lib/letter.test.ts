import { describe, expect, it } from "vitest";
import {
  bodyChars,
  editParagraph,
  isLetterSource,
  letterDigest,
  letterFileError,
  letterInRange,
  letterReady,
  LETTER_WORDS,
  MIN_LETTER_CHARS,
  removeParagraph,
} from "./letter";

const para = (n: number, text: string) => ({ id: `ml-${String(n).padStart(2, "0")}`, text, tags: [] });

describe("a pack letter's word count (6 Dec)", () => {
  it("is measured against the range the agent writes to, not 250–350", () => {
    expect(LETTER_WORDS).toEqual({ min: 150, max: 230 });
    expect(letterInRange(190)).toBe(true);
    expect(letterInRange(150)).toBe(true);
    expect(letterInRange(230)).toBe(true);
    expect(letterInRange(149)).toBe(false);
    expect(letterInRange(300)).toBe(false);
  });
});

describe("the master cover letter (6 Dec)", () => {
  it("takes the files the agent can read, and not a CV's YAML", () => {
    expect(letterFileError("letter.pdf")).toBeNull();
    expect(letterFileError("Letter.DOCX")).toBeNull();
    expect(letterFileError("letter.txt")).toBeNull();
    expect(letterFileError("cv.yaml")).toMatch(/PDF, DOCX or text/);
    expect(letterFileError("letter.doc")).toMatch(/"letter.doc"/);
  });

  it("asks for more letter under the agent's floor", () => {
    const short = [para(1, "I'd like the job.")];
    expect(letterReady(short).ok).toBe(false);
    expect(letterReady(short).message).toMatch(/voice/);
    const enough = [para(1, "a".repeat(MIN_LETTER_CHARS - 50)), para(2, "b".repeat(60))];
    expect(bodyChars(enough)).toBe(MIN_LETTER_CHARS + 10);
    expect(letterReady(enough)).toEqual({ ok: true });
    expect(letterReady([para(1, "c".repeat(7000))]).ok).toBe(true);
  });

  it("edits and removes a paragraph without touching the others", () => {
    const letter = [para(1, "One."), para(2, "Two."), para(3, "Three.")];
    expect(editParagraph(letter, 1, "Deux.").map((p) => p.text)).toEqual(["One.", "Deux.", "Three."]);
    expect(removeParagraph(letter, 0).map((p) => p.id)).toEqual(["ml-02", "ml-03"]);
    expect(letter.map((p) => p.text)).toEqual(["One.", "Two.", "Three."]);
  });

  it("says what is saved", () => {
    expect(letterDigest(null)).toBe("Not added yet");
    expect(letterDigest({ paragraphs: [para(1, "x")], version: 1, savedAt: "2026-12-06T10:00:00.000Z" })).toBe("1 paragraph · version 1");
    expect(letterDigest({ paragraphs: [para(1, "x"), para(2, "y")], version: 3, savedAt: "" })).toBe("2 paragraphs · version 3");
  });

  it("tells a letter paragraph's id from a CV line's", () => {
    expect(isLetterSource("ml-01")).toBe(true);
    expect(isLetterSource("exp-idsu-01")).toBe(false);
    expect(isLetterSource("ml-")).toBe(false);
  });
});

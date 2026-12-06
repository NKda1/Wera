// 6 Dec: the cover letter, as the web app reads it. The master cover letter — the person's own, which
// every pack's letter is adapted from (`services/agent/wera_agent/nodes/letter_adapt.py`) — and the
// word range a pack's letter is written to.
import type { Bullet, MasterLetter } from "./types";

/** The range the agent writes a letter to (`nodes/tailor.py` TARGET_MIN_WORDS / TARGET_MAX_WORDS,
 *  LTR-01). The review badge said 250–350 while every letter aimed for 150–230, so a letter on
 *  target was shown as short. */
export const LETTER_WORDS = { min: 150, max: 230 } as const;

export function letterInRange(words: number): boolean {
  return words >= LETTER_WORDS.min && words <= LETTER_WORDS.max;
}

/** What the file picker offers. Markdown is read as text too, but isn't offered. */
export const LETTER_ACCEPT = ".pdf,.docx,.txt";
const LETTER_FILES = new Set(["pdf", "docx", "txt", "md"]);

/** The agent's limits on a letter's body (`services/master_letter.py`): under the floor there is no
 *  voice to learn; over the ceiling it is clipped. */
export const MIN_LETTER_CHARS = 300;
export const MAX_LETTER_CHARS = 6000;

/** Why a file can't be a letter, or null when WERA can read it. A CV's YAML export is the one to catch. */
export function letterFileError(name: string): string | null {
  const ext = name.toLowerCase().split(".").pop() ?? "";
  return LETTER_FILES.has(ext) ? null : `WERA can read a cover letter as a PDF, DOCX or text file. "${name}" isn't one of those.`;
}

export function bodyChars(paragraphs: Bullet[]): number {
  return paragraphs.reduce((n, p) => n + p.text.trim().length, 0);
}

/** Whether the paragraphs can be saved, and if not, what to do about it — the agent's own rule,
 *  said before the round trip. */
export function letterReady(paragraphs: Bullet[]): { ok: boolean; message?: string } {
  const chars = bodyChars(paragraphs);
  if (chars < MIN_LETTER_CHARS) {
    return { ok: false, message: "Add a little more of your letter: WERA needs a paragraph or two to learn your voice from." };
  }
  if (chars > MAX_LETTER_CHARS) {
    return { ok: true, message: "This is long for one letter; WERA keeps the first two pages or so." };
  }
  return { ok: true };
}

export function editParagraph(paragraphs: Bullet[], index: number, text: string): Bullet[] {
  return paragraphs.map((p, i) => (i === index ? { ...p, text } : p));
}

/** Without one paragraph. The agent numbers them again on save, so the ids left can have a gap. */
export function removeParagraph(paragraphs: Bullet[], index: number): Bullet[] {
  return paragraphs.filter((_, i) => i !== index);
}

/** "4 paragraphs · version 2", or "Not added yet". */
export function letterDigest(letter: MasterLetter | null): string {
  if (!letter) return "Not added yet";
  const n = letter.paragraphs.length;
  return `${n} paragraph${n === 1 ? "" : "s"} · version ${letter.version}`;
}

/** A source id that is a paragraph of the master letter (`ml-01`), not a CV line. */
export function isLetterSource(id: string): boolean {
  return /^ml-\d+$/.test(id);
}

import "server-only";

// CV-03: an uploaded CV, turned into plain text for the agent to structure.
//
// This lives in the web app for the same reason PDF *export* does (ARCHITECTURE §4): the
// libraries are here. The agent never receives a file — it receives text — so a corrupt
// document fails in this process, and a 6 MB PDF never crosses the loopback boundary.
//
// Nothing here interprets the text. Which line is a job title and which is a date is the
// model's job (`cv.parse`), and the ids come from `domain/cv_build.py`. All this does is get
// the words out in the right order.
//
// 15 Dec (M41): a file is a stranger's input, so it is checked before a parser sees it. The
// request's size is checked before the form is read (the header, then a counted stream), the
// first bytes must be what the extension says (`%PDF-`, or a zip with `word/document.xml` in it
// whose contents don't unpack past `MAX_UNZIPPED_BYTES`), a PDF has at most `MAX_PAGES` pages, and
// the parse has `PARSE_TIMEOUT_MS` to finish.
//
// The parse runs on the request's own thread, not a `worker_threads` worker. A worker needs a
// file of its own that Next's bundler would have to emit and the standalone build trace, and
// unpdf and mammoth would have to resolve from inside it; none of that can be verified short of
// a production build, and a parser that silently fails to load would turn every upload into an
// error. The limits above bound the work instead: 10 MB, 10 pages, a capped unzip, and a deadline
// that rejects the request (and destroys the PDF) when it passes. pdf.js yields between pages, so
// the deadline is reached on a slow file; what it can't interrupt is one pathological page.

import mammoth from "mammoth";
import { extractText, getDocumentProxy } from "unpdf";
import { ApiError } from "./http";

/** A CV is one or two pages. Past this it's a portfolio or a thesis, and the agent truncates
 *  it anyway — refusing here means the person hears why instead of wondering. */
export const MAX_BYTES = 10 * 1024 * 1024;

/** The whole multipart request: the file plus its boundary and headers, which are small. */
export const MAX_REQUEST_BYTES = MAX_BYTES + 64 * 1024;

/** A CV is one or two pages; ten is a long academic one. Past this it's something else. */
export const MAX_PAGES = 10;

/** How long a parse may take. A real CV takes well under a second. */
export const PARSE_TIMEOUT_MS = 15_000;

/** What a DOCX may unpack to, by its own directory. A 10 MB CV's XML is a few MB; a zip bomb's is
 *  gigabytes, and mammoth would try to hold all of it. */
export const MAX_UNZIPPED_BYTES = 50 * 1024 * 1024;

/** Below this there's nothing a model could read, and a scan is the usual reason. */
const MIN_CHARS = 120;

export type CvFileKind = "pdf" | "docx" | "yaml" | "text";

const EXTENSIONS: Record<string, CvFileKind> = {
  pdf: "pdf",
  docx: "docx",
  yaml: "yaml",
  yml: "yaml",
  txt: "text",
  md: "text",
};

export const ACCEPT = ".pdf,.docx,.yaml,.yml,.txt,.md";

export function kindOf(filename: string): CvFileKind | null {
  const ext = filename.toLowerCase().split(".").pop() ?? "";
  return EXTENSIONS[ext] ?? null;
}

/** Collapses the runs of whitespace a PDF extractor leaves behind, without losing the line
 *  breaks — the model reads headings and bullets off those lines. */
function tidy(raw: string): string {
  return raw
    .replace(/\r\n?/g, "\n")
    .replace(/[\u00a0\u2007\u202f]/g, " ") // the non-breaking spaces PDF extractors emit
    .split("\n")
    .map((line) => line.replace(/[ \t]+/g, " ").trimEnd())
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function tooLarge(bytes?: number): ApiError {
  const limit = `${MAX_BYTES / 1024 / 1024} MB`;
  return new ApiError(
    413,
    "FILE_TOO_LARGE",
    bytes === undefined
      ? `That file is over the ${limit} limit. A CV this large is usually a scan.`
      : `That file is ${(bytes / 1024 / 1024).toFixed(1)} MB and the limit is ${limit}. A CV this large is usually a scan.`,
  );
}

/** The request body, counted as it arrives and abandoned past `limit`. A missing or lying
 *  `Content-Length` can't make the server hold more than the limit. */
async function readCapped(body: ReadableStream<Uint8Array> | null, limit: number): Promise<Uint8Array> {
  if (!body) return new Uint8Array();
  const reader = body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > limit) {
      await reader.cancel().catch(() => undefined);
      throw tooLarge();
    }
    chunks.push(value);
  }
  const out = new Uint8Array(total);
  let at = 0;
  for (const chunk of chunks) {
    out.set(chunk, at);
    at += chunk.byteLength;
  }
  return out;
}

/**
 * The file in an upload request (M41). Its size is checked before the form is parsed:
 * `req.formData()` would buffer whatever was sent, so the declared length is refused first and
 * the body is then read through a counter that stops at the limit.
 */
export async function uploadedFile(req: Request): Promise<File> {
  const declared = Number(req.headers.get("content-length"));
  if (Number.isFinite(declared) && declared > MAX_REQUEST_BYTES) throw tooLarge(declared);
  const body = await readCapped(req.body, MAX_REQUEST_BYTES);
  let value: FormDataEntryValue | null;
  try {
    const form = await new Response(body as BlobPart, { headers: { "content-type": req.headers.get("content-type") ?? "" } }).formData();
    value = form.get("file");
  } catch {
    throw new ApiError(400, "BAD_REQUEST", "That upload couldn't be read. Try choosing the file again.");
  }
  if (!(value instanceof File) || !value.name) throw new ApiError(422, "VALIDATION", "Choose a file to upload.");
  return value;
}

/** Rejects with a timeout once `ms` pass, calling `stop` so the losing parse can let go. */
export async function withDeadline<T>(work: Promise<T>, ms: number, stop?: () => void): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      stop?.();
      reject(new ApiError(422, "FILE_TIMEOUT", "That file took too long to read. Export it again from your word processor, or paste the text instead."));
    }, ms);
  });
  work.catch(() => undefined); // a parse that fails after the deadline has nobody to tell
  try {
    return await Promise.race([work, deadline]);
  } finally {
    clearTimeout(timer);
  }
}

const decoder = new TextDecoder("latin1");

/** A PDF's header sits in its first kilobyte; a few generators put junk before it. */
function looksLikePdf(bytes: Uint8Array): boolean {
  return decoder.decode(bytes.subarray(0, 1024)).includes("%PDF-");
}

type ZipEntry = { name: string; size: number };

/**
 * A zip's entries, read from its central directory without unpacking anything, or `null` when
 * it isn't a zip WERA will open. A DOCX is a zip; reading the directory is how a file that only
 * claims to be one, or one that unpacks to gigabytes, is turned away before mammoth sees it.
 * The sizes are the zip's own claims; a zip that lies about them still meets the deadline.
 */
export function zipEntries(bytes: Uint8Array): ZipEntry[] | null {
  if (bytes.length < 22 || bytes[0] !== 0x50 || bytes[1] !== 0x4b || bytes[2] !== 0x03 || bytes[3] !== 0x04) return null;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  // The end-of-directory record is the last thing in the file, before a comment of up to 64 KB.
  let end = -1;
  for (let i = bytes.length - 22; i >= Math.max(0, bytes.length - 22 - 0xffff); i--) {
    if (view.getUint32(i, true) === 0x06054b50) {
      end = i;
      break;
    }
  }
  if (end < 0) return null;
  const count = view.getUint16(end + 10, true);
  let at = view.getUint32(end + 16, true);
  if (count === 0xffff || at === 0xffffffff) return null; // zip64: no CV needs one
  const entries: ZipEntry[] = [];
  for (let n = 0; n < count; n++) {
    if (at + 46 > bytes.length || view.getUint32(at, true) !== 0x02014b50) return null;
    const size = view.getUint32(at + 24, true);
    const nameLength = view.getUint16(at + 28, true);
    const skip = view.getUint16(at + 30, true) + view.getUint16(at + 32, true);
    if (at + 46 + nameLength > bytes.length) return null;
    entries.push({ name: decoder.decode(bytes.subarray(at + 46, at + 46 + nameLength)), size });
    at += 46 + nameLength + skip;
  }
  return entries;
}

function checkDocx(bytes: Uint8Array, name: string): void {
  const entries = zipEntries(bytes);
  if (!entries || !entries.some((e) => e.name === "word/document.xml")) {
    throw new ApiError(422, "BAD_FILE", `"${name}" isn't a Word document inside. If it's an older .doc file, save it as .docx first.`);
  }
  const unpacked = entries.reduce((sum, e) => sum + e.size, 0);
  if (entries.length > 2000 || unpacked > MAX_UNZIPPED_BYTES) {
    throw new ApiError(422, "BAD_FILE", `"${name}" unpacks to far more than a CV does. Save it again from your word processor, or export it as a PDF.`);
  }
}

/** Text files are text: valid UTF-8 and no NUL bytes, which a renamed binary always has. */
function fromText(bytes: Uint8Array, name: string): string {
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    text = "\u0000";
  }
  if (text.includes("\u0000")) {
    throw new ApiError(422, "BAD_FILE", `"${name}" isn't a text file inside. Upload the PDF or DOCX it came from, or paste the text instead.`);
  }
  return text;
}

async function fromPdf(bytes: Uint8Array, name: string, timeoutMs: number): Promise<string> {
  if (!looksLikePdf(bytes)) {
    throw new ApiError(422, "BAD_FILE", `"${name}" isn't a PDF inside. Export the CV as a PDF from your word processor, or paste the text instead.`);
  }
  let pdf: Awaited<ReturnType<typeof getDocumentProxy>> | undefined;
  let pages: string[];
  try {
    pages = await withDeadline(
      (async () => {
        pdf = await getDocumentProxy(bytes);
        if (pdf.numPages > MAX_PAGES) {
          throw new ApiError(
            422,
            "TOO_MANY_PAGES",
            `That PDF has ${pdf.numPages} pages and WERA reads CVs of up to ${MAX_PAGES}. Upload the CV on its own, or paste the text instead.`,
          );
        }
        return (await extractText(pdf, { mergePages: false })).text;
      })(),
      timeoutMs,
      () => void pdf?.loadingTask.destroy().catch(() => undefined),
    );
  } catch (err) {
    if (err instanceof ApiError) throw err;
    throw new ApiError(422, "BAD_FILE", "That PDF couldn't be opened. If it's password-protected, remove the password and try again.");
  } finally {
    void pdf?.loadingTask.destroy().catch(() => undefined);
  }
  // Page order is the reading order; a blank page between sections is not a paragraph break.
  return tidy(pages.filter((p) => p.trim()).join("\n\n"));
}

async function fromDocx(bytes: Uint8Array, name: string, timeoutMs: number): Promise<string> {
  checkDocx(bytes, name);
  try {
    // `extractRawText` keeps paragraph breaks and drops styling, which is exactly the shape
    // the model wants: bullets stay on their own lines, fonts carry no meaning.
    const { value } = await withDeadline(mammoth.extractRawText({ buffer: Buffer.from(bytes) }), timeoutMs);
    return tidy(value);
  } catch (err) {
    if (err instanceof ApiError) throw err;
    throw new ApiError(422, "BAD_FILE", "That DOCX couldn't be read. If it's an older .doc file, save it as .docx first.");
  }
}

export type Extracted = { kind: CvFileKind; text: string };

/** The uploaded file as text, or an `ApiError` saying what to do about it. `timeoutMs` is for tests. */
export async function extractCvText(file: File, { timeoutMs = PARSE_TIMEOUT_MS }: { timeoutMs?: number } = {}): Promise<Extracted> {
  const kind = kindOf(file.name);
  if (!kind) {
    throw new ApiError(422, "BAD_FILE", `WERA can read PDF, DOCX and its own YAML. "${file.name}" isn't one of those.`);
  }
  if (file.size > MAX_BYTES) throw tooLarge(file.size);

  const bytes = new Uint8Array(await file.arrayBuffer());
  const text =
    kind === "pdf"
      ? await fromPdf(bytes, file.name, timeoutMs)
      : kind === "docx"
        ? await fromDocx(bytes, file.name, timeoutMs)
        : tidy(fromText(bytes, file.name));

  // A scanned CV is a real and common case, and "nothing was found" sends people looking for a
  // bug. Naming the cause is the difference between a dead end and a next step.
  if (kind !== "yaml" && text.length < MIN_CHARS) {
    throw new ApiError(
      422,
      "NO_TEXT",
      text.length === 0
        ? "That file has no text in it — it's an image or a scan. Export the CV from your word processor, or paste the text instead."
        : "That file has almost no text in it, so it's probably a scan. Export it from your word processor, or paste the text instead.",
    );
  }
  return { kind, text };
}

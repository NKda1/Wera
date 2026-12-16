import { forward } from "@/lib/server/agent";
import { extractCvText, uploadedFile } from "@/lib/server/cv-upload";
import { ApiError } from "@/lib/server/http";
import { letterFileError } from "@/lib/letter";

/**
 * 6 Dec: upload a cover letter (PDF, DOCX or text) and get its body paragraphs back, as a
 * `MasterLetter` with an empty `savedAt`. Nothing is saved.
 *
 * The file is read here with the CV upload's reader (`extractCvText`: unpdf, mammoth, 10 MB), for the
 * same reason as a CV: the agent's API stays JSON-only. What it gets is text, and it takes the
 * greeting, sign-off and contact lines off in code (`services/master_letter.py`).
 */
export async function POST(req: Request) {
  // 15 Dec (M41): the size is checked before the form is read, and the read itself is capped.
  let file: File;
  try {
    file = await uploadedFile(req);
  } catch (err) {
    if (err instanceof ApiError) {
      return Response.json({ error: { code: err.code, message: err.message.replace(/\bA CV\b/g, "A letter") } }, { status: err.status });
    }
    return Response.json({ error: { code: "BAD_REQUEST", message: "That upload couldn't be read. Try choosing the file again." } }, { status: 400 });
  }
  const refused = letterFileError(file.name);
  if (refused) return Response.json({ error: { code: "BAD_FILE", message: refused } }, { status: 422 });

  let text: string;
  try {
    ({ text } = await extractCvText(file));
  } catch (err) {
    if (err instanceof ApiError) {
      // The reader's messages name a CV; this is a letter.
      const message = err.message.replace(/\bA CV\b/g, "A letter").replace(/\bthe CV\b/g, "the letter").replace(/\bCV\b/g, "letter");
      return Response.json({ error: { code: err.code, message } }, { status: err.status });
    }
    return Response.json(
      { error: { code: "BAD_FILE", message: `WERA couldn't read "${file.name}". If it opens in a word processor, try exporting it as a PDF.` } },
      { status: 422 },
    );
  }
  return forward(new Request(req.url, { method: "POST", body: JSON.stringify({ text }) }), "/letter/master/parse");
}

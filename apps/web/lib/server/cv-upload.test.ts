// CV-03: getting the words out of an uploaded file. What the words *mean* is the agent's job.

import { Document, Packer, Paragraph } from "docx";
import { describe, expect, it } from "vitest";
import { extractCvText, kindOf, MAX_BYTES, MAX_PAGES, MAX_REQUEST_BYTES, uploadedFile, withDeadline, zipEntries } from "./cv-upload";
import { ApiError } from "./http";

const CV_LINES = [
  "Ada Whitfield",
  "Backend engineer working on payments infrastructure",
  "London, United Kingdom",
  "",
  "Experience",
  "Senior Backend Engineer, Quillpay — Mar 2023 – present",
  "- Rebuilt the settlement ledger, cutting reconciliation time from six hours to twelve minutes",
  "- Owned the Stripe webhook pipeline through two PCI audits",
  "",
  "Skills",
  "Python, PostgreSQL, FastAPI, Stripe, Docker",
];

function file(name: string, bytes: Uint8Array | string, size?: number): File {
  const f = new File([typeof bytes === "string" ? bytes : (bytes as unknown as BlobPart)], name);
  if (size !== undefined) Object.defineProperty(f, "size", { value: size });
  return f;
}

async function docx(lines: string[]): Promise<Uint8Array> {
  const doc = new Document({ sections: [{ children: lines.map((text) => new Paragraph(text)) }] });
  return new Uint8Array(await Packer.toBuffer(doc));
}

/** The error a caller actually sees, rather than letting the assertion swallow it. */
async function failure(fn: () => Promise<unknown>): Promise<ApiError> {
  try {
    await fn();
  } catch (err) {
    if (err instanceof ApiError) return err;
    throw err;
  }
  throw new Error("expected an ApiError, but it succeeded");
}

describe("which files are accepted", () => {
  it.each([
    ["cv.pdf", "pdf"],
    ["My CV.PDF", "pdf"],
    ["cv.docx", "docx"],
    ["master-cv-v4.yaml", "yaml"],
    ["master-cv-v4.yml", "yaml"],
    ["cv.txt", "text"],
  ])("%s is read as %s", (name, kind) => {
    expect(kindOf(name)).toBe(kind);
  });

  it.each(["cv.doc", "cv.pages", "cv.png", "cv", "cv.pdf.exe"])("%s is refused", (name) => {
    expect(kindOf(name)).toBeNull();
  });

  it("names the formats it does take, rather than just saying no", async () => {
    const err = await failure(() => extractCvText(file("cv.pages", "x".repeat(500))));
    expect(err.code).toBe("BAD_FILE");
    expect(err.message).toContain("PDF, DOCX");
    expect(err.message).toContain("cv.pages");
  });

  it("says how big the file was and what the limit is", async () => {
    const err = await failure(() => extractCvText(file("cv.pdf", "x", MAX_BYTES + 1)));
    expect(err.status).toBe(413);
    expect(err.message).toContain("10 MB");
  });
});

describe("DOCX", () => {
  it("keeps the line structure the model reads headings and bullets off", async () => {
    const text = (await extractCvText(file("cv.docx", await docx(CV_LINES)))).text;
    const lines = text.split("\n").filter(Boolean);
    expect(lines[0]).toBe("Ada Whitfield");
    expect(lines).toContain("Experience");
    expect(lines).toContain("- Owned the Stripe webhook pipeline through two PCI audits");
  });

  it("reports the kind it read, so the route knows whether a model is needed", async () => {
    expect((await extractCvText(file("cv.docx", await docx(CV_LINES)))).kind).toBe("docx");
  });

  it("tells a .doc user what to do instead of failing silently", async () => {
    const err = await failure(() => extractCvText(file("cv.docx", "not a zip at all, just text".repeat(20))));
    expect(err.code).toBe("BAD_FILE");
    expect(err.message).toContain(".docx");
  });
});

describe("a scan with no text layer", () => {
  it("is named as a scan, because that is the actionable part", async () => {
    // A valid DOCX whose only content is too short to be a CV — the same shape a scanned
    // page produces, and the case where "nothing found" sends people hunting for a bug.
    const scanned = await docx(["Ada"]);
    const err = await failure(() => extractCvText(file("cv.docx", scanned)));
    expect(err.code).toBe("NO_TEXT");
    expect(err.message).toMatch(/scan/);
    expect(err.message).toMatch(/paste/i);
  });
});

describe("YAML and plain text", () => {
  it("passes YAML through untouched, so a WERA export round-trips without a model", async () => {
    const yaml = "version: 4\nperson:\n  name: Ada Whitfield\n";
    const out = await extractCvText(file("cv.yaml", yaml));
    expect(out.kind).toBe("yaml");
    expect(out.text).toContain("name: Ada Whitfield");
  });

  it("does not apply the scan check to YAML, which is legitimately short", async () => {
    await expect(extractCvText(file("cv.yml", "version: 1\n"))).resolves.toBeTruthy();
  });

  it("normalises the whitespace a PDF leaves behind without losing the lines", async () => {
    const messy = `Ada \u00a0 Whitfield\r\n London\r\n\n\n\nExperience   \r\n${"-  a bullet line that is long enough to clear the minimum ".repeat(3)}`;
    const { text } = await extractCvText(file("cv.txt", messy));
    expect(text).toContain("Ada Whitfield");
    expect(text).not.toContain("\r");
    expect(text).not.toContain("\u00a0");
    expect(text).not.toMatch(/\n{3,}/);
    expect(text.split("\n")).toContain("Experience");
  });
});

// ---------------------------------------------------------------------------
// M41 (15 Dec): a file is checked before a parser sees it.

/** A real PDF of `pages` pages, each with a line of text, built by hand so the test needs no
 *  PDF library: the objects, then an xref table with each one's true offset. */
function pdf(pages: number, line = "Ada Whitfield, backend engineer, payments infrastructure, London."): Uint8Array {
  const objects: string[] = [];
  const kids = Array.from({ length: pages }, (_, i) => `${4 + i * 2} 0 R`).join(" ");
  objects.push("<< /Type /Catalog /Pages 2 0 R >>");
  objects.push(`<< /Type /Pages /Kids [${kids}] /Count ${pages} >>`);
  objects.push("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>");
  for (let i = 0; i < pages; i++) {
    const stream = `BT /F1 12 Tf 72 720 Td (${line} Page ${i + 1}.) Tj ET`;
    objects.push(`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents ${5 + i * 2} 0 R >>`);
    objects.push(`<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`);
  }
  let out = "%PDF-1.4\n";
  const offsets: number[] = [];
  objects.forEach((body, i) => {
    offsets.push(out.length);
    out += `${i + 1} 0 obj\n${body}\nendobj\n`;
  });
  const xref = out.length;
  out += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  out += offsets.map((o) => `${String(o).padStart(10, "0")} 00000 n \n`).join("");
  out += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return new TextEncoder().encode(out);
}

/** A stored (uncompressed) zip of `entries`, with whatever sizes its directory is told to claim. */
function zip(entries: { name: string; data?: string; claims?: number }[]): Uint8Array {
  const enc = new TextEncoder();
  const parts: Uint8Array[] = [];
  const central: Uint8Array[] = [];
  let offset = 0;
  for (const { name, data = "", claims } of entries) {
    const n = enc.encode(name);
    const d = enc.encode(data);
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    local.setUint32(18, d.length, true);
    local.setUint32(22, claims ?? d.length, true);
    local.setUint16(26, n.length, true);
    parts.push(new Uint8Array(local.buffer), n, d);
    const dir = new DataView(new ArrayBuffer(46));
    dir.setUint32(0, 0x02014b50, true);
    dir.setUint32(20, d.length, true);
    dir.setUint32(24, claims ?? d.length, true);
    dir.setUint16(28, n.length, true);
    dir.setUint32(42, offset, true);
    central.push(new Uint8Array(dir.buffer), n);
    offset += 30 + n.length + d.length;
  }
  const size = central.reduce((s, c) => s + c.length, 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, entries.length, true);
  end.setUint16(10, entries.length, true);
  end.setUint32(12, size, true);
  end.setUint32(16, offset, true);
  const all = [...parts, ...central, new Uint8Array(end.buffer)];
  const out = new Uint8Array(all.reduce((s, c) => s + c.length, 0));
  let at = 0;
  for (const c of all) {
    out.set(c, at);
    at += c.length;
  }
  return out;
}

describe("what a file is, whatever it's called", () => {
  it("reads a real PDF", async () => {
    const { kind, text } = await extractCvText(file("cv.pdf", pdf(2)));
    expect(kind).toBe("pdf");
    expect(text).toContain("Ada Whitfield");
  });

  it.each([
    ["a text file", "x".repeat(500)],
    ["a zip", zip([{ name: "word/document.xml", data: "<w/>" }])],
    ["a PNG", new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, ...new Uint8Array(400)])],
  ])("refuses %s renamed to .pdf", async (_what, bytes) => {
    const err = await failure(() => extractCvText(file("cv.pdf", bytes)));
    expect(err.code).toBe("BAD_FILE");
    expect(err.message).toContain("isn't a PDF");
  });

  it("refuses a PDF renamed to .docx", async () => {
    const err = await failure(() => extractCvText(file("cv.docx", pdf(1))));
    expect(err.code).toBe("BAD_FILE");
    expect(err.message).toContain(".docx");
  });

  it("refuses a zip with no word/document.xml in it", async () => {
    const bytes = zip([{ name: "xl/workbook.xml", data: "<x/>" }, { name: "[Content_Types].xml", data: "<t/>" }]);
    const err = await failure(() => extractCvText(file("cv.docx", bytes)));
    expect(err.code).toBe("BAD_FILE");
    expect(err.message).toContain("isn't a Word document");
  });

  it("refuses a zip that unpacks to far more than a CV, before unpacking it", async () => {
    const bomb = zip([{ name: "word/document.xml", data: "<w/>", claims: 4_000_000_000 }]);
    const err = await failure(() => extractCvText(file("cv.docx", bomb)));
    expect(err.code).toBe("BAD_FILE");
    expect(err.message).toContain("unpacks");
  });

  it("reads a real DOCX's directory", async () => {
    const names = zipEntries(await docx(CV_LINES))?.map((e) => e.name);
    expect(names).toContain("word/document.xml");
  });

  it("refuses a binary renamed to .txt or .yaml", async () => {
    for (const name of ["cv.txt", "cv.yaml"]) {
      const err = await failure(() => extractCvText(file(name, pdf(1).slice(0, 10).fill(0, 5))));
      expect(err.code).toBe("BAD_FILE");
    }
  });
});

describe("how much of it", () => {
  it(`reads a PDF of ${MAX_PAGES} pages`, async () => {
    await expect(extractCvText(file("cv.pdf", pdf(MAX_PAGES)))).resolves.toBeTruthy();
  });

  it(`refuses one of more than ${MAX_PAGES} pages, saying how many`, async () => {
    const err = await failure(() => extractCvText(file("cv.pdf", pdf(MAX_PAGES + 2))));
    expect(err.code).toBe("TOO_MANY_PAGES");
    expect(err.message).toContain(`${MAX_PAGES + 2} pages`);
  });

  it("gives up on a parse that runs past its deadline, and tells the parse to stop", async () => {
    let stopped = false;
    const never = new Promise<string>(() => undefined);
    const err = await failure(() => withDeadline(never, 5, () => (stopped = true)));
    expect(err.code).toBe("FILE_TIMEOUT");
    expect(err.message).toMatch(/paste the text/);
    expect(stopped).toBe(true);
  });
});

describe("the upload request", () => {
  function upload(body: BodyInit, headers: Record<string, string> = {}): Request {
    return new Request("http://localhost/api/cv/upload", { method: "POST", body, headers, duplex: "half" } as RequestInit);
  }

  it("is refused by its Content-Length before the form is read", async () => {
    let pulled = false;
    const body = new ReadableStream<Uint8Array>(
      {
        pull() {
          pulled = true;
        },
      },
      { highWaterMark: 0 }, // nothing is pulled until someone reads
    );
    const err = await failure(() =>
      uploadedFile(upload(body, { "content-length": String(MAX_REQUEST_BYTES + 1), "content-type": "multipart/form-data; boundary=x" })),
    );
    expect(err.status).toBe(413);
    expect(err.message).toContain("10 MB");
    expect(pulled).toBe(false);
  });

  it("stops reading a body with no length once it passes the limit", async () => {
    let sent = 0;
    const chunk = new Uint8Array(1024 * 1024);
    const body = new ReadableStream<Uint8Array>({
      pull(controller) {
        sent += chunk.length;
        if (sent > 100 * 1024 * 1024) controller.close();
        else controller.enqueue(chunk);
      },
    });
    const err = await failure(() => uploadedFile(upload(body, { "content-type": "multipart/form-data; boundary=x" })));
    expect(err.status).toBe(413);
    expect(sent).toBeLessThan(MAX_REQUEST_BYTES + 4 * chunk.length);
  });

  it("gives back the file from a normal upload", async () => {
    const form = new FormData();
    form.set("file", file("cv.txt", "hello"));
    const got = await uploadedFile(upload(form));
    expect(got.name).toBe("cv.txt");
  });

  it("asks for a file when there isn't one", async () => {
    const err = await failure(() => uploadedFile(upload(new FormData())));
    expect(err.code).toBe("VALIDATION");
  });
});

import { forward } from "@/lib/server/agent";

/** 6 Dec: a cover letter's text pasted in. Returns its body paragraphs as a `MasterLetter` with an
 *  empty `savedAt`; nothing is saved until `PUT /api/letter/master`. */
export async function POST(req: Request) {
  return forward(req, "/letter/master/parse");
}

import { forward } from "@/lib/server/agent";

/** CV-10: the master CV in the editor, saved or not, as page images with each line's checks. Saves nothing. */
export async function POST(req: Request) {
  return forward(req, "/cv/preview");
}

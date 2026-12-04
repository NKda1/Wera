import { forward } from "@/lib/server/agent";

/** 4 Dec (M9): the master CV reviewed against every job its searches scored — the mean fit, its
 *  parts, each search title and the top gaps — with the review kept for this version. No model call. */
export async function GET(req: Request) {
  return forward(req, "/cv/strength");
}

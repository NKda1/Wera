import { forward } from "@/lib/server/agent";

/** 15 Dec (M49): "Improve with Luna" — Luna's rewrite of the summary, every line and the skills list,
 *  each line held to its original (`ImproveProposal`). Nothing is saved; "Update CV" is `PUT /api/cv`. */
export async function POST(req: Request) {
  return forward(req, "/cv/improve");
}

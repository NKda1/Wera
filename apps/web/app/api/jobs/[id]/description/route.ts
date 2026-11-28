import { forward, seg } from "@/lib/server/agent";
import type { IdContext } from "@/lib/server/http";

/** 23 Nov (MATCH-04): the full ad for a job WERA has only a summary of — pasted, looked for again,
 *  or done without ("anyway"). Approves a job not yet approved; redrafts a pack waiting for review. */
export async function POST(req: Request, { params }: IdContext) {
  const { id } = await params;
  return forward(req, `/jobs/${seg(id)}/description`);
}

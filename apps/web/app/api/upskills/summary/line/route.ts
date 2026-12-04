import { forward } from "@/lib/server/agent";

/** 4 Dec (M7): Luna's suggested CV line for a skill the person says they have. A paid call that
 *  saves nothing — the page saves the line, as edited, with the skill. Budget and key errors, and
 *  the 422 for a CV with no role, come back in the agent's usual error shape. */
export async function POST(req: Request) {
  return forward(req, "/upskills/summary/line");
}

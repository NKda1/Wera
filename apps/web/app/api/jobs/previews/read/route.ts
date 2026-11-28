import { forward } from "@/lib/server/agent";

/** 23 Nov (SRCH-26): many previews read in full and scored as one run — the best N the section
 *  lists, or the ones ticked. Progress on the run panel; never the job API's tracked link. */
export async function POST(req: Request): Promise<Response> {
  return forward(req, "/jobs/previews/read");
}

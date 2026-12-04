import { forward, seg } from "@/lib/server/agent";
import type { IdContext } from "@/lib/server/http";

/** 3 Dec: the pack's ATS report measured again against the current master CV. Code only, no model call. */
export async function POST(req: Request, { params }: IdContext) {
  const { id } = await params;
  return forward(req, `/applications/${seg(id)}/ats/recheck`);
}

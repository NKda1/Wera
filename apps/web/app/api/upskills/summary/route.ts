import { forward } from "@/lib/server/agent";

/** 3 Dec: the Upskills page's AI summary. GET is the kept one for the current report (or none, or
 *  stale); POST writes it with the model, which spends — budget and key errors come back in the
 *  agent's usual error shape. */
export async function GET(req: Request) {
  return forward(req, "/upskills/summary");
}

export async function POST(req: Request) {
  return forward(req, "/upskills/summary");
}

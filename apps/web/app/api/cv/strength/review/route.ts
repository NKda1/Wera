import { forward } from "@/lib/server/agent";

/** 4 Dec (M9): Luna's review of the CV-strength numbers. The kept one for this version unless
 *  `?force=true`; else written with the model, which spends — budget and key errors come back in the
 *  agent's usual error shape. */
export async function POST(req: Request) {
  return forward(req, "/cv/strength/review");
}

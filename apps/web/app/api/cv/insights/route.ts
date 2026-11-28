import { forward } from "@/lib/server/agent";

/** CV-11: how the saved master CV performs against the recent jobs, by line and by skill. No model call. */
export async function GET(req: Request) {
  return forward(req, "/cv/insights");
}

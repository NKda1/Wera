import { forward } from "@/lib/server/agent";

/** 15 Dec (M49): "Improve with Luna", step one — the keywords the CV backs and the gaps to tick. */
export async function GET(req: Request) {
  return forward(req, "/cv/improve/keywords");
}

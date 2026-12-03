import { forward } from "@/lib/server/agent";

// PRF-07 (1 Dec): the Job Type QA's answers. GET answers 404 NOT_ANSWERED until they are saved.
export async function GET(req: Request) {
  return forward(req, "/persona");
}

export async function PUT(req: Request) {
  return forward(req, "/persona");
}

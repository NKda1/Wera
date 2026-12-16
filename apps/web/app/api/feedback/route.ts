import { forward } from "@/lib/server/agent";

// 15 Dec (M46): the Feedback button. The agent checks the message (1–2000 characters) and the rating (1–5),
// keeps only the page's path, and stores it against the signed-in account (`feedback`, migration 0034).
export async function POST(req: Request) {
  return forward(req, "/feedback");
}

import { forward } from "@/lib/server/agent";

// 15 Dec (M46): the latest feedback for the admin page. The agent checks the role and, hosted, the second
// factor (`require_admin`).
export async function GET(req: Request) {
  return forward(req, "/admin/feedback");
}

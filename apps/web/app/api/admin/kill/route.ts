import { forward } from "@/lib/server/agent";

// 15 Dec (M45): the kill switches. The agent checks the role and, hosted, the second factor (`require_admin`),
// and audits every change (`kill.set`).
export async function GET(req: Request) {
  return forward(req, "/admin/kill");
}

export async function POST(req: Request) {
  return forward(req, "/admin/kill");
}

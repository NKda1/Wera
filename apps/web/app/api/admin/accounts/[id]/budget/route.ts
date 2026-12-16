import { forward, seg } from "@/lib/server/agent";
import type { IdContext } from "@/lib/server/http";

// 15 Dec (M42): an admin sets an account's weekly model budget (null: back to the platform's). The agent
// checks the role and, hosted, the second factor (`require_admin`), and audits the change.
export async function POST(req: Request, { params }: IdContext) {
  const { id } = await params;
  return forward(req, `/admin/accounts/${seg(id)}/budget`);
}

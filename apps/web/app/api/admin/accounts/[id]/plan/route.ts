import { forward, seg } from "@/lib/server/agent";
import type { IdContext } from "@/lib/server/http";

// 15 Dec (M47): an admin sets an account's plan (beta, standard or pro). The agent checks the role and, hosted,
// the second factor (`require_admin`), and audits the change (`plans.set_plan`, which Stripe will call too).
export async function POST(req: Request, { params }: IdContext) {
  const { id } = await params;
  return forward(req, `/admin/accounts/${seg(id)}/plan`);
}

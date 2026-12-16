import { forward } from "@/lib/server/agent";

// 15 Dec (M47): the account's plan, its limits and what it has used of each, for Settings' "Your plan" card.
export async function GET(req: Request) {
  return forward(req, "/account/plan");
}

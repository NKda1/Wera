import { forward } from "@/lib/server/agent";

// 19 Dec: the role families the saved CV points to, for onboarding's "Roles you fit". 503 NOT_SEEDED
// before a CV is saved.
export async function GET(req: Request) {
  return forward(req, "/persona/suggestions");
}

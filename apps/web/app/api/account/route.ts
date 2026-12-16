import { NextResponse, type NextRequest } from "next/server";

import { forward } from "@/lib/server/agent";

// 15 Dec (M43): "Delete my account" in Settings. The body is the typed confirmation (`{"confirm": "DELETE"}`),
// checked by the agent, which erases every row, Redis key and graph thread the account has and, on
// Supabase, its sign-in (`auth.users`) in the same transaction (`services/erase.py`). The web app holds no
// service-role key (SEC-04): the agent's database role deletes the sign-in. On success the person is signed
// out here: every `sb-` cookie is expired, as /auth/signout does, since the session's user no longer exists.
export async function DELETE(request: NextRequest) {
  const answer = await forward(request, "/account");
  const response = new NextResponse(answer.body, { status: answer.status, headers: answer.headers });
  if (answer.ok) {
    for (const { name } of request.cookies.getAll()) {
      if (name.startsWith("sb-")) response.cookies.set(name, "", { maxAge: 0, path: "/" });
    }
  }
  return response;
}

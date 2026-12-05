import { NextResponse, type NextRequest } from "next/server";

import { turnOffDigest } from "@/lib/server/agent";
import { publicUrl } from "@/lib/server/env";

// The new-jobs email's off switch (5 Dec). Two callers, both signed out:
// - the inbox's own Unsubscribe button (RFC 8058): a POST to the `List-Unsubscribe` address, with the
//   account and token in the URL and `List-Unsubscribe=One-Click` as the body. It wants a 2xx, no page.
// - the confirm page (/email/off), whose form posts the same two fields.
// The agent checks the token against the account (`wera_agent/email/links.py`).

export async function POST(request: NextRequest) {
  const query = request.nextUrl.searchParams;
  const form = await request.formData().catch(() => null);
  const field = (name: string) => String(form?.get(name) ?? query.get(name) ?? "").trim();
  const account = field("a");
  const token = field("t");
  const oneClick = form?.get("List-Unsubscribe") === "One-Click";

  let done = false;
  if (account && token) {
    try {
      done = await turnOffDigest(account, token);
    } catch {
      done = false;
    }
  }
  if (oneClick) return new NextResponse(done ? "Unsubscribed" : "Link not valid", { status: done ? 200 : 400 });
  const page = new URL("/email/off", publicUrl());
  page.searchParams.set(done ? "done" : "error", "1");
  return NextResponse.redirect(page, { status: 303 });
}

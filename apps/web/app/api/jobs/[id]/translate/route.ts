import { forward, seg } from "@/lib/server/agent";
import type { IdContext } from "@/lib/server/http";

/** 4 Dec (M13): the job ad in `?to=` (en, de, fr or es): one fast-tier call on the first click, kept until the post changes. */
export async function POST(req: Request, { params }: IdContext) {
  const { id } = await params;
  return forward(req, `/jobs/${seg(id)}/translate`);
}

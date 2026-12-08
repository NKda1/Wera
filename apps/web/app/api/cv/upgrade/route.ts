import { forward } from "@/lib/server/agent";

/** 7 Dec (M26): "Upgrade your CV" — the person's paragraph written by Luna as bullets and skills for
 *  one role or project (`UpgradeProposal`). Nothing is saved; "Update CV" is `PUT /api/cv`. */
export async function POST(req: Request) {
  return forward(req, "/cv/upgrade");
}

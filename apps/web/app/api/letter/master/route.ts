import { forward } from "@/lib/server/agent";

// 6 Dec: the master cover letter, which every pack's letter is adapted from. GET answers 404
// NO_MASTER_LETTER until one is saved (it's optional); DELETE answers `null`.
export async function GET(req: Request) {
  return forward(req, "/letter/master");
}

export async function PUT(req: Request) {
  return forward(req, "/letter/master");
}

export async function DELETE(req: Request) {
  return forward(req, "/letter/master");
}

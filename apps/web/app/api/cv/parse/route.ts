import { forward } from "@/lib/server/agent";

/** CV-03: CV text pasted in rather than uploaded. Returns a proposal (`CvProposal`: the CV and the
 *  contact details found on it); nothing is saved. */
export async function POST(req: Request) {
  return forward(req, "/cv/parse");
}

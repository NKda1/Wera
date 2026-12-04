import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { VENDOR_NAMES } from "@/lib/format";
import { agent } from "@/lib/server/agent";
import { ApiError } from "@/lib/server/http";
import { ReviewScreen } from "../_components/ReviewScreen";

export const metadata: Metadata = { title: "Review pack" };

/** Started now, maybe never read (a 404 below): its failure must not be an unhandled rejection. */
function started<T>(p: Promise<T>): Promise<T> {
  p.catch(() => {});
  return p;
}

export default async function ReviewPackPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  // 4 Dec (M4): the CV and its lines don't depend on the pack, so they start with it rather than
  // after it. The job did wait on the pack (for its id), and only for the ATS vendor's name on the
  // Answers tab, so it no longer holds the page: it streams. A job that can't be read leaves the
  // name off rather than failing the pack.
  const pack = started(agent.getApplication(id));
  const cv = started(agent.getCv());
  const lines = started(agent.cvLines());
  const vendor = pack
    .then((app) => agent.getJob(app.jobId))
    .then((job) => (job.ats ? VENDOR_NAMES[job.ats.vendor] : undefined))
    .catch(() => undefined);
  let app;
  try {
    app = await pack;
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) notFound();
    throw err;
  }
  const [masterCv, cvLines] = await Promise.all([cv, lines]);
  return <ReviewScreen initial={app} cv={masterCv} lines={cvLines} vendor={vendor} />;
}

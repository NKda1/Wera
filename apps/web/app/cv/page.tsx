import type { Metadata } from "next";
import { agent } from "@/lib/server/agent";
import { CvEditor } from "./CvEditor";

export const metadata: Metadata = { title: "Master CV" };

export default async function CvPage() {
  const [cv, contact, settings] = await Promise.all([agent.getCv(), agent.getContact(), agent.getSettings()]);
  return <CvEditor initialCv={cv} initialContact={contact} allowClearJobs={settings.allowClearJobs} />;
}

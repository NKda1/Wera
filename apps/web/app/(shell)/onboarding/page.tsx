import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { agent } from "@/lib/server/agent";
import { onboarded } from "@/lib/server/onboarding";
import { OnboardingFlow } from "./OnboardingFlow";

export const metadata: Metadata = { title: "Set up WERA" };

export default async function OnboardingPage() {
  if (await onboarded()) redirect("/jobs");
  // The QA's saved answers too (1 Dec), so someone who left after answering finds them again.
  const [sites, options, persona] = await Promise.all([agent.sites(), agent.personaOptions(), agent.persona()]);
  return <OnboardingFlow sites={sites} options={options} persona={persona} />;
}

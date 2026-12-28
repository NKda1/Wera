import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { agent } from "@/lib/server/agent";
import { hasCv, onboarded } from "@/lib/server/onboarding";
import { currentAccount } from "@/lib/server/account";
import { onboardingField } from "@/lib/studyFields";
import { OnboardingFlow } from "./OnboardingFlow";
import { resumeStep } from "./_lib/steps";

export const metadata: Metadata = { title: "Set up WERA" };

export default async function OnboardingPage({ searchParams }: { searchParams: Promise<{ field?: string }> }) {
  if (await onboarded()) redirect("/jobs");
  // 19 Dec: "What did you study?" from the landing page: the link's, else the one kept at sign-up; an
  // unknown value is dropped.
  const field = onboardingField((await searchParams).field, (await currentAccount())?.studyField);
  // The QA's saved answers too (1 Dec), so someone who left after answering finds them again.
  const [places, options, persona, cv] = await Promise.all([agent.places(), agent.personaOptions(), agent.persona(), hasCv()]);
  return <OnboardingFlow places={places} options={options} persona={persona} field={field} start={resumeStep({ cv, persona: persona !== null })} />;
}

import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { agent } from "@/lib/server/agent";
import { onboarded } from "@/lib/server/onboarding";
import { OnboardingFlow } from "./OnboardingFlow";

export const metadata: Metadata = { title: "Set up WERA" };

export default async function OnboardingPage() {
  if (await onboarded()) redirect("/jobs");
  return <OnboardingFlow sites={await agent.sites()} />;
}

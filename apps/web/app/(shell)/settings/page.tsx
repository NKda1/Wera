import type { Metadata } from "next";
import { currentAccount } from "@/lib/server/account";
import { agent } from "@/lib/server/agent";
import { SettingsScreen } from "./SettingsScreen";

export const metadata: Metadata = { title: "Settings" };

export default async function SettingsPage() {
  // The Job Type QA's answers and what it offers (PRF-07, 1 Dec), for the "The job you want" card.
  // Hosted, the signed-in account for the Account card (3 Dec); self-hosted there is none and no card.
  const [initial, persona, personaOptions, sites, account] = await Promise.all([
    agent.getSettings(),
    agent.persona(),
    agent.personaOptions(),
    agent.sites(),
    currentAccount(),
  ]);
  return <SettingsScreen initial={initial} persona={persona} personaOptions={personaOptions} sites={sites} account={account ? { email: account.email } : null} />;
}

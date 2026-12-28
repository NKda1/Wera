import type { Metadata } from "next";
import { currentAccount } from "@/lib/server/account";
import { agent } from "@/lib/server/agent";
import { NoticeToast } from "@/lib/ui/NoticeToast";
import { SettingsScreen } from "./SettingsScreen";

export const metadata: Metadata = { title: "Settings" };

// `?notice=` (5 Dec): the sign-in email change, from /auth/email and from the emailed link back here.
export default async function SettingsPage({ searchParams }: { searchParams: Promise<{ notice?: string }> }) {
  const { notice } = await searchParams;
  // The Job Type QA's answers and what it offers (PRF-07, 1 Dec), for the "The job you want" card.
  // Hosted, the signed-in account for the Account card (3 Dec); self-hosted there is none and no card.
  const [initial, persona, personaOptions, places, account] = await Promise.all([
    agent.getSettings(),
    agent.persona(),
    agent.personaOptions(),
    agent.places(),
    currentAccount(),
  ]);
  return (
    <>
      <NoticeToast notice={notice} />
      <SettingsScreen initial={initial} persona={persona} personaOptions={personaOptions} places={places} account={account ? { email: account.email } : null} />
    </>
  );
}

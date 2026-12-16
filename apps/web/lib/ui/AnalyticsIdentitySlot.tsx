import { currentAccount } from "../server/account";
import { analyticsId, posthogSettings } from "../server/analytics";
import { AnalyticsIdentity } from "./Analytics";

/** 15 Dec (M46): the signed-in account, by its hashed id, for PostHog. Nothing when PostHog is off
 *  (self-hosted, or no project key) or nobody is signed in. Streams in its own `<Suspense>`. */
export async function AnalyticsIdentitySlot() {
  if (!posthogSettings()) return null;
  const account = await currentAccount().catch(() => null);
  return account ? <AnalyticsIdentity id={analyticsId(account.id)} /> : null;
}

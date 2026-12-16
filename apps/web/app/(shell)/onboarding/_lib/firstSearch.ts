// 15 Dec (M46): the first search starts itself when onboarding saves the profile. The person used to land on
// /jobs with an empty list and a Search button to find; now /jobs opens with the run's progress (its
// `activeRunIds`). The channels are the ones the profile has on, as the Search dialog ticks them.

import type { IntakeChannel, SearchProfile } from "@/lib/types";

/** What the Search dialog would tick: every channel the profile has on. */
export function firstSearchChannels(profile: Pick<SearchProfile, "channels">): IntakeChannel[] {
  const out: IntakeChannel[] = [];
  if (profile.channels.boardSearch) out.push("board_search");
  if (profile.channels.inbox) out.push("email_alert");
  if (profile.channels.watchlist) out.push("watchlist");
  return out;
}

export type FirstSearch = { started: true } | { started: false; message?: string };

/** Start it, unless one is already running (`RUN_ACTIVE`, which /jobs shows anyway) or no channel is on.
 *  Never throws: a search that didn't start is a note on /jobs, not a lost profile. */
export async function startFirstSearch(
  profile: Pick<SearchProfile, "channels">,
  start: (channels: IntakeChannel[]) => Promise<unknown>,
): Promise<FirstSearch> {
  const channels = firstSearchChannels(profile);
  if (!channels.length) return { started: false };
  try {
    await start(channels);
    return { started: true };
  } catch (err) {
    const code = (err as { code?: unknown })?.code;
    if (code === "RUN_ACTIVE") return { started: false };
    return { started: false, message: err instanceof Error ? err.message : "Your first search didn't start." };
  }
}

import "server-only";

import { agent } from "./agent";
import { ApiError } from "./http";

// Whether this account has a CV and a search profile yet. A new account has neither, and its screens
// can't load until it does, so it is sent to set them up first (onboarding, 30 Nov).
export async function onboarded(): Promise<boolean> {
  return (await hasCv()) && saved(agent.getProfile());
}

/** Whether a CV is saved: onboarding resumes after it (19 Dec). */
export function hasCv(): Promise<boolean> {
  return saved(agent.getCv());
}

async function saved(read: Promise<unknown>): Promise<boolean> {
  try {
    await read;
    return true;
  } catch (err) {
    if (err instanceof ApiError && err.code === "NOT_SEEDED") return false;
    throw err;
  }
}

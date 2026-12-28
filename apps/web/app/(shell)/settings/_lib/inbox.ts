import type { SecretStatus } from "@/lib/types";

/** Whether the job-alert inbox can be checked (20 Dec): only with its password set on the server. Without
 *  it the card says so instead of offering a "Check now" that can only fail. */
export function inboxState(secret: SecretStatus): { connected: boolean; note: string | null } {
  if (secret === "set") return { connected: true, note: null };
  return {
    connected: false,
    note:
      secret === "invalid"
        ? "Not connected: the inbox password on the server was refused. Check ALERTS_IMAP_APP_PASSWORD."
        : "Not connected: the inbox password isn't set on the server (ALERTS_IMAP_APP_PASSWORD).",
  };
}

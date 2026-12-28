import { describe, expect, it } from "vitest";

import { inboxState } from "./inbox";

describe("the job-alert inbox card (20 Dec)", () => {
  it("offers a check only when the inbox password is set", () => {
    // The beta: a green dot and "Check now" on a server with no inbox password; the click could only fail (422).
    expect(inboxState("set")).toEqual({ connected: true, note: null });
    expect(inboxState("missing").connected).toBe(false);
    expect(inboxState("missing").note).toMatch(/ALERTS_IMAP_APP_PASSWORD/);
    expect(inboxState("invalid").connected).toBe(false);
  });
});

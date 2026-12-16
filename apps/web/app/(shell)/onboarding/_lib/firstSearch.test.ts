import { describe, expect, it, vi } from "vitest";

import { ApiRequestError } from "@/lib/api";

import { firstSearchChannels, startFirstSearch } from "./firstSearch";

// 15 Dec (M46): onboarding starts the first search itself.
const on = { channels: { boardSearch: true, inbox: false, watchlist: true } };

describe("the first search", () => {
  it("searches the channels the profile has on", () => {
    expect(firstSearchChannels(on)).toEqual(["board_search", "watchlist"]);
    expect(firstSearchChannels({ channels: { boardSearch: false, inbox: false, watchlist: false } })).toEqual([]);
  });

  it("starts it", async () => {
    const start = vi.fn().mockResolvedValue({ runIds: ["run-1"] });
    expect(await startFirstSearch(on, start)).toEqual({ started: true });
    expect(start).toHaveBeenCalledWith(["board_search", "watchlist"]);
  });

  it("leaves a running search alone, quietly", async () => {
    const start = vi.fn().mockRejectedValue(new ApiRequestError(409, "RUN_ACTIVE", "Board search already running."));
    expect(await startFirstSearch(on, start)).toEqual({ started: false });
  });

  it("says why when it couldn't start, and never throws", async () => {
    const start = vi.fn().mockRejectedValue(new ApiRequestError(402, "BUDGET", "This week's budget is spent."));
    expect(await startFirstSearch(on, start)).toEqual({ started: false, message: "This week's budget is spent." });
  });

  it("asks nothing with every channel off", async () => {
    const start = vi.fn();
    expect(await startFirstSearch({ channels: { boardSearch: false, inbox: false, watchlist: false } }, start)).toEqual({ started: false });
    expect(start).not.toHaveBeenCalled();
  });
});

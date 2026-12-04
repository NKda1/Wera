import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { startPolling } from "./poll";

function fakePage(hidden = false) {
  const page = {
    isHidden: hidden,
    shown: [] as Array<() => void>,
    hidden: () => page.isHidden,
    onShown: (fn: () => void) => {
      page.shown.push(fn);
      return () => {
        page.shown = page.shown.filter((f) => f !== fn);
      };
    },
    show: () => {
      page.isHidden = false;
      page.shown.forEach((f) => f());
    },
  };
  return page;
}

describe("startPolling", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("never starts a call while the last one is still answering", async () => {
    let open = 0;
    let most = 0;
    const answers: Array<() => void> = [];
    const fn = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          open += 1;
          most = Math.max(most, open);
          answers.push(() => {
            open -= 1;
            resolve();
          });
        }),
    );
    const poller = startPolling(fn, 2000, fakePage());
    await vi.advanceTimersByTimeAsync(2000);
    expect(fn).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(10_000); // a 7 s answer: nothing more is asked meanwhile
    expect(fn).toHaveBeenCalledTimes(1);
    answers.shift()?.();
    await vi.advanceTimersByTimeAsync(1999);
    expect(fn).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(fn).toHaveBeenCalledTimes(2);
    expect(most).toBe(1);
    poller.stop();
  });

  it("asks nothing while the page is hidden, and asks at once when it is shown", async () => {
    const page = fakePage(true);
    const fn = vi.fn(async () => undefined);
    const poller = startPolling(fn, 2000, page);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(fn).not.toHaveBeenCalled();
    page.show();
    await vi.advanceTimersByTimeAsync(0);
    expect(fn).toHaveBeenCalledTimes(1);
    poller.stop();
  });

  it("keeps going after a failed call, and stops when told", async () => {
    const fn = vi.fn(async () => {
      throw new Error("agent down");
    });
    const poller = startPolling(fn, 1000, fakePage());
    await vi.advanceTimersByTimeAsync(3000);
    expect(fn).toHaveBeenCalledTimes(3);
    poller.stop();
    await vi.advanceTimersByTimeAsync(5000);
    expect(fn).toHaveBeenCalledTimes(3);
  });
});

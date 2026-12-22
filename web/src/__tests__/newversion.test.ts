// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import { loadNewVersion } from "../lib/newVersion";

describe("a tab that was open before a deploy", () => {
  const reload = vi.fn();
  beforeEach(() => {
    vi.restoreAllMocks();
    reload.mockReset();
    sessionStorage.clear();
  });

  it("loads the page it is going to, once a minute at most", () => {
    const clock = vi.spyOn(Date, "now").mockReturnValue(1_000_000);
    loadNewVersion(reload);
    loadNewVersion(reload); // the new version lacks the script as well: that is a fault
    expect(reload).toHaveBeenCalledTimes(1);
    clock.mockReturnValue(1_000_000 + 60_000); // the next deploy
    loadNewVersion(reload);
    expect(reload).toHaveBeenCalledTimes(2);
  });

  it("stays where it is when it cannot remember that it tried, or is offline", () => {
    const store = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    loadNewVersion(reload);
    store.mockRestore();
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    loadNewVersion(reload);
    expect(reload).not.toHaveBeenCalled();
  });
});

// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { whileHere } from "../lib/leaving";
import { loadNewVersion } from "../lib/newVersion";

/** Firefox and Safari stop whatever a page is still fetching when its reader sets out for another. */
describe("a page whose reader is on the way to another", () => {
  const leave = () => window.dispatchEvent(new Event("beforeunload"));
  const shown = (persisted: boolean) =>
    window.dispatchEvent(Object.assign(new Event("pageshow"), { persisted }));
  const said = vi.fn();
  const get = vi.fn();
  beforeEach(() => {
    vi.useFakeTimers();
    said.mockReset();
    get.mockReset().mockRejectedValueOnce(new Error("stopped")).mockResolvedValue("there");
  });
  afterEach(() => {
    shown(true); // or the next test begins with a reader who is leaving
    vi.useRealTimers();
  });

  it("says nothing of what was stopped, and fetches it again if they are still here", async () => {
    leave();
    void whileHere(get).then(said, said);
    await vi.advanceTimersByTimeAsync(9_999);
    expect(said).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(said).toHaveBeenCalledWith("there");
  });

  it("fetches it again at once when they come back to it", async () => {
    leave();
    void whileHere(get).then(said, said);
    await vi.advanceTimersByTimeAsync(5_000);
    shown(false); // the page itself has only now been loaded to its end
    await vi.advanceTimersByTimeAsync(0);
    expect(said).not.toHaveBeenCalled();
    shown(true);
    await vi.advanceTimersByTimeAsync(0);
    expect(said).toHaveBeenCalledWith("there");
  });

  it("tells what fails when they are here", async () => {
    get.mockReset().mockRejectedValue(new Error("offline"));
    void whileHere(get).catch(said);
    await vi.advanceTimersByTimeAsync(0);
    expect(said).toHaveBeenCalledTimes(1);
    leave();
    void whileHere(get).catch(said);
    await vi.advanceTimersByTimeAsync(10_000); // it fails again, and they have not left
    expect(said).toHaveBeenCalledTimes(2);
    void whileHere(get).catch(said);
    await vi.advanceTimersByTimeAsync(0);
    expect(said).toHaveBeenCalledTimes(3);
    expect(get).toHaveBeenCalledTimes(4);
  });

  it("is not loaded anew, which would call them back", () => {
    const reload = vi.fn();
    sessionStorage.clear();
    leave();
    loadNewVersion(reload);
    vi.advanceTimersByTime(59_999);
    loadNewVersion(reload);
    expect(reload).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    loadNewVersion(reload);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("is loaded anew when they have come back to it", () => {
    const reload = vi.fn();
    sessionStorage.clear();
    leave();
    shown(true);
    loadNewVersion(reload);
    expect(reload).toHaveBeenCalledTimes(1);
  });
});

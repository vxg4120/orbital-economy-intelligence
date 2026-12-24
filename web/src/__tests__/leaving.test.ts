// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { whileHere } from "../lib/leaving";

/** Firefox and Safari stop whatever a page is still fetching when its reader sets out for another. */
describe("a page whose reader is on the way to another", () => {
  const leave = (how = "beforeunload") => window.dispatchEvent(new Event(how));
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

  // iPhones do not tell before the other page is there
  it.each(["beforeunload", "pagehide"])("says nothing of what was stopped after %s, and fetches it again if they are still here", async (how) => {
    leave(how);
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

  it("fetches it once more when they set out again in the meantime", async () => {
    get.mockReset().mockRejectedValueOnce(new Error("stopped")).mockRejectedValueOnce(new Error("stopped"));
    get.mockResolvedValue("there");
    leave();
    await vi.advanceTimersByTimeAsync(4_000);
    void whileHere(get).then(said, said);
    await vi.advanceTimersByTimeAsync(5_000);
    leave();
    await vi.advanceTimersByTimeAsync(1_000); // ten seconds after the first time
    expect(get).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(8_999);
    expect(said).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(said).toHaveBeenCalledWith("there");
  });

  it("tells at once what the server has answered", async () => {
    leave();
    void whileHere(get, (error) => (error as Error).message === "stopped").catch(said);
    await vi.advanceTimersByTimeAsync(0);
    expect(said).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledTimes(1);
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
});

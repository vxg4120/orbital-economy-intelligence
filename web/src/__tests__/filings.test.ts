import { afterEach, describe, expect, it, vi } from "vitest";
import { emptyCopy } from "../lib/filingsCopy";

/** The empty-state copy for the pending-filings list is chosen from the filter the page answered
    for; the three branches read differently and only a search offers "clear search". */
describe("emptyCopy", () => {
  it("names the query (and the cohort) and offers to clear the search", () => {
    const c = emptyCopy("acme", "spacex");
    expect(c.title).toBe("No pending applications match");
    expect(c.message).toContain("Nothing matches “acme” in cohort spacex");
    expect(c.clearable).toBe(true);
    expect(emptyCopy("acme", "").message).toContain("Nothing matches “acme”.");
  });
  it("points at the cohort filter when only the cohort is set", () => {
    const c = emptyCopy("", "spacex");
    expect(c.title).toBe("No pending applications match");
    expect(c.message).toBe("Nothing is pending from cohort spacex. Clear the cohort filter to see every application.");
    expect(c.clearable).toBe(false);
  });
  it("says the queue is empty when nothing is filtered", () => {
    expect(emptyCopy("", "")).toEqual({
      title: "No pending applications",
      message: "The pending queue is empty.",
      clearable: false,
    });
  });
});

/** Offline, a page is cut out of the fixture the way the API cuts it out of the table. */
describe("the offline list", () => {
  afterEach(() => vi.unstubAllEnvs());

  it("comes in pages", async () => {
    vi.stubEnv("VITE_API_MOCK", "1");
    vi.resetModules();
    const { getPendingFilings } = await import("../api/client");
    const page = async (offset: number) => {
      const { rows, total } = await getPendingFilings("", "", 10, offset);
      return [rows.length, total];
    };
    expect(await page(0)).toEqual([10, 31]);
    expect(await page(20)).toEqual([5, 31]); // the fixture holds 25 of the 31
    expect(await page(800)).toEqual([0, 31]);
  });
});

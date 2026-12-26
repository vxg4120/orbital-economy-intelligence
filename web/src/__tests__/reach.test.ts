import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReachabilityResponse, SatellitePass } from "../api/types";
import {
  fmtDuration,
  hasLanded,
  nextStep,
  parseNorad,
  passLine,
  readPasted,
  readSpot,
  sweepCount,
  untilNextTurn,
  whyNoPasses,
} from "../lib/reach";

const NOW = new Date(2026, 11, 22, 14, 30, 0); // in the zone the tests run in, like the page's times
beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
});
afterEach(() => {
  vi.useRealTimers();
});

/** A number field made "52.52000813404954" of the first, and "33.87" of one in the south. */
describe("a pasted place", () => {
  it.each([
    ["52.520008, 13.404954", ["52.520008", "13.404954"]],
    ["-33.87,151.21", ["-33.87", "151.21"]],
    ["\u221233.87 151.21\n", ["-33.87", "151.21"]],
    ["52.52; 13.4", ["52.52", "13.4"]],
    ["52, 13", ["52", "13"]],
    ["33.86785\u00b0 S, 151.20732\u00b0 E", ["-33.86785", "151.20732"]],
    ["40.7128\u00b0N 74.006\u00b0W", ["40.7128", "-74.006"]],
    ["\u221233.87", ["-33.87"]],
    [" 74.006\u00b0 w ", ["-74.006"]],
    ["+52.5", ["52.5"]],
  ])("is read as a map writes it: %s", (text, angles) => {
    expect(readPasted(text)).toEqual(angles);
  });

  it.each(["52.52", " -33.87 ", "52,52", "52\u00b031\u2032N", "52.52 13.4 7", "Berlin", ""])(
    "is left to the field where it is a plain number, or no place: %s",
    (text) => {
      expect(readPasted(text)).toBeNull();
    },
  );
});

describe("the place", () => {
  it("is kept to two decimals, about a kilometre", () => {
    expect(readSpot("34.052235", "-118.243683")).toEqual({ lat: 34.05, lon: -118.24 });
    expect(readSpot(" 0 ", "-0.001")).toEqual({ lat: 0, lon: 0 });
    expect(Object.is(readSpot("0", "-0.001")!.lon, 0)).toBe(true); // -0 would be written "-0"
  });

  it("is only a place when both numbers are on the globe", () => {
    for (const [lat, lon] of [["", "5"], ["5", " "], ["91", "5"], ["5", "180.01"], ["x", "5"], ["1e3", "5"]]) {
      expect(readSpot(lat, lon)).toBeNull();
    }
  });
});

describe("a NORAD number", () => {
  it("is digits and nothing else", () => {
    expect(parseNorad("25544")).toBe(25544);
    expect(parseNorad(" 5 ")).toBe(5);
    for (const text of [null, "", "0", "-5", "5.5", "1e3", "ISS", "1234567890"]) expect(parseNorad(text)).toBeNull();
  });
});

const sky = (shown: number, total?: number) =>
  ({ visible: Array.from({ length: shown }), visible_total: total }) as ReachabilityResponse;

describe("the count of a sweep", () => {
  it.each([
    [sky(60, 336), 10, "highest 60 of 336 above 10 degrees"],
    [sky(200, 1166), 0, "highest 200 of 1,166 above the horizon"],
    [sky(41, 41), 30, "all 41 above 30 degrees"],
    [sky(1, 1), 30, "1 above 30 degrees"],
    [sky(0, 0), 30, "0 above 30 degrees"],
  ])("says how much of the sky is listed", (answer, floor, text) => {
    expect(sweepCount(answer, floor, Math.max(60, answer.visible.length))).toBe(text);
  });

  it("does not make up a total an older API leaves out", () => {
    expect(sweepCount(sky(60), 10, 60)).toBe("highest 60 above 10 degrees");
    expect(sweepCount(sky(41), 10, 60)).toBe("all 41 above 10 degrees");
    expect(nextStep(60, undefined)).toBeNull();
  });

  it("offers the rest in steps", () => {
    expect(nextStep(60, 1166)).toEqual({ limit: 200, label: "Show the highest 200" });
    expect(nextStep(200, 1166)).toEqual({ limit: 500, label: "Show the highest 500" });
    expect(nextStep(500, 1166)).toEqual({ limit: 2000, label: "Show all 1,166" });
    expect(nextStep(2000, 2500)).toBeNull();
    expect(nextStep(60, 60)).toBeNull();
  });
});

/** Minutes from now. */
const at = (minutes: number) => new Date(NOW.getTime() + minutes * 60_000).toISOString();
const pass = (rise: number, set: number, more: Partial<SatellitePass> = {}): SatellitePass => ({
  rise: at(rise),
  rise_azimuth_deg: 238,
  peak: at((rise + set) / 2),
  peak_elevation_deg: 58.13,
  peak_azimuth_deg: 304,
  set: at(set),
  set_azimuth_deg: 38,
  duration_s: (set - rise) * 60,
  in_progress: rise <= 0,
  ...more,
});

describe("the schedule in a sentence", () => {
  it("names the next pass, and its day once when that is not today", () => {
    expect(passLine([pass(20, 26)], 10, 24)).toBe(
      "Next pass: it rises at 14:50:00 in the WSW, is highest at 14:53:00 (58.1°) and sets at 14:56:00 in the NE.",
    );
    expect(passLine([pass(15 * 60, 15 * 60 + 6)], 10, 24)).toBe(
      "Next pass: it rises on Dec 23 at 05:30 in the WSW, is highest at 05:33 (58.1°) and sets at 05:36 in the NE.",
    );
    // over midnight: from a today to a tomorrow
    expect(passLine([pass(568, 574)], 10, 24)).toBe(
      "Next pass: it rises at 23:58:00 in the WSW, is highest on Dec 23 at 00:01 (58.1°) and sets on Dec 23 at 00:04 in the NE.",
    );
  });

  it("says that a satellite is up, since when and until when", () => {
    expect(passLine([pass(-3, 4), pass(90, 96)], 10, 24)).toBe(
      "Up now: it rose at 14:27:00 in the WSW and sets at 14:34:00 in the NE. It comes back at 16:00:00.",
    );
  });

  it("gives no direction for a rise or a set it has not seen", () => {
    expect(passLine([pass(-600, 600, { up_at_start: true, up_at_end: true })], 0, 24)).toBe(
      "Up now: it has been up since before 04:30:00 and is still up on Dec 23 at 00:30.",
    );
  });

  it("says that a geostationary satellite stays, and that some never come", () => {
    expect(passLine([pass(0, 1440, { always_up: true })], 10, 24)).toBe(
      "It stays above 10 degrees all day: from here it neither rises nor sets. Its highest point is 58.1° in the NW.",
    );
    expect(passLine([], 0, 24)).toBe("No pass above the horizon here in the next 24 hours.");
  });

  it("splits a length once it is rounded", () => {
    expect([59.6, 419.6, 3599.6, 18_300].map(fmtDuration)).toEqual(["1m 00s", "7m 00s", "1h 00m", "5h 05m"]);
  });
});

describe("the next look at a schedule", () => {
  const now = NOW.getTime();
  it("comes when a pass begins or ends", () => {
    expect(untilNextTurn([pass(-3, 4), pass(90, 96)], now)).toBe(4 * 60_000 + 1000);
    expect(untilNextTurn([pass(20, 26)], now)).toBe(20 * 60_000 + 1000);
    expect(untilNextTurn([pass(0, 1440, { always_up: true })], now)).toBe(1440 * 60_000 + 1000);
  });

  it("is never at once, whatever the visitor's clock says", () => {
    expect(untilNextTurn([pass(-90, -80)], now)).toBe(60_000);
    expect(untilNextTurn([], now)).toBe(3_600_000);
  });
});

describe("a satellite without passes", () => {
  it("is explained in the API's own facts", () => {
    const get = (detail: string) => whyNoPasses(`404 ${detail} for /reachability/passes?norad=5`);
    // a lander on the Moon: its decay date is no reentry
    expect(get("ODYSSEUS has a decay date in the catalogs (2024-02-22)")).toBe(
      "ODYSSEUS has a decay date in the catalogs (February 22, 2024), so this page has no passes for it.",
    );
    // GCAT knows of HETE 2 only that it was in 2025
    expect(get("HETE 2 (FREEDOM) has a decay date in the catalogs (2025)")).toBe(
      "HETE 2 (FREEDOM) has a decay date in the catalogs (2025), so this page has no passes for it.",
    );
    expect(get("ONYX 5 has a decay date in the catalogs (April 2022)")).toContain("in the catalogs (April 2022),");
    expect(get("no satellite with that norad id")).toBe("No satellite in the catalog has this NORAD number.");
    expect(get("no fresh elements for that norad id")).toContain("no element set from the last 14 days");
  });

  it("leaves every other failure to the error panel", () => {
    expect(whyNoPasses("503 Service Unavailable for /reachability/passes")).toBeNull();
    expect(whyNoPasses("404 Not Found for /reachability/passes")).toBeNull();
  });

  it("is down from the catalogued day on, not before it", () => {
    expect(hasLanded(null)).toBe(false);
    expect(hasLanded("1979-07-11")).toBe(true);
    expect(hasLanded(new Date().toISOString().slice(0, 10))).toBe(true);
    expect(hasLanded("2027-01-02")).toBe(false);
  });
});

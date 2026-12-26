// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { altitudeTicks, dayTicks, LifeTrack, LifeTrackFoot } from "../components/LifeTrack";
import type { LifeTrack as Track } from "../api/types";

/** The legend line is shared by the chart and the review case's loading placeholder, so the
    placeholder is the chart's height at every width: the markup must stay the same block. */
describe("LifeTrackFoot", () => {
  it("renders the legend and the right-hand readout in the chart's own foot markup", () => {
    expect(renderToStaticMarkup(<LifeTrackFoot right="NORAD 25544 · 30 days · 29 points" />)).toBe(
      '<div class="lifetrack__foot"><span class="hint">mean altitude in km · shaded from perigee to apogee</span><span class="hint num">NORAD 25544 · 30 days · 29 points</span></div>',
    );
  });
});

/** The live chart of the space station had ticks at 428, 420, 415 and 410, and its months repeated. */
describe("the axes of the life track", () => {
  it.each([
    ["the space station", 411.2, 428.3, [410, 420, 430]],
    ["a satellite that keeps its orbit", 549.7, 550.1, [546, 548, 550, 552]],
    ["one that comes down", 152, 561, [0, 200, 400, 600]],
    ["one on a long ellipse", 480, 39_750, [0, 20_000, 40_000]],
    ["one that stands still above the equator", 35_781, 35_799, [35_780, 35_790, 35_800]],
    ["one measured once", 500, 500, [498, 500, 502]],
  ])("has even steps for %s", (_, lo, hi, ticks) => {
    expect(altitudeTicks(lo, hi)).toEqual(ticks);
  });

  it.each([
    ["every month", "2026-07-07", "2026-12-23", 6, ["Aug'26", "Sep'26", "Oct'26", "Nov'26", "Dec'26"]],
    ["every second month where the room is short", "2026-07-07", "2026-12-23", 4, ["Sep'26", "Nov'26"]],
    ["quarters of a year and a half", "2025-06-30", "2026-12-23", 6, [
      "Jul'25", "Oct'25", "Jan'26", "Apr'26", "Jul'26", "Oct'26",
    ]],
    ["the month it starts with", "2026-01-01", "2026-03-31", 9, ["Jan'26", "Feb'26", "Mar'26"]],
    ["days of a short track", "2026-11-25", "2026-12-23", 5, ["Nov 25", "Dec 5", "Dec 15"]],
    ["both ends of two days", "2026-12-22", "2026-12-23", 5, ["Dec 22", "Dec 23"]],
    ["the only day", "2026-12-23", "2026-12-23", 5, ["Dec 23"]],
  ])("names %s", (_, first, last, most, labels) => {
    const ticks = dayTicks(first, last, most);
    expect(ticks.map((t) => t.label)).toEqual(labels);
    // and each of them stands on the axis
    expect(ticks.every((t) => t.day >= first && t.day <= last)).toBe(true);
  });
});

/** A satellite at 500 km for ten days, not heard from for eighty, and at 400 km since. */
const point = (day: string, altitude: number | null) => ({
  day,
  sma_km: altitude === null ? null : 6378.137 + altitude,
  perigee_km: altitude === null ? null : altitude - 5,
  apogee_km: altitude === null ? null : altitude + 5,
  elsets: 2,
});
const FELL: Track = {
  norad_id: 7,
  span_days: 100,
  points: [
    point("2026-01-01", 500),
    point("2026-01-11", 500),
    point("2026-04-01", 400),
    point("2026-04-06", null),
    point("2026-04-11", 400),
  ],
};

describe("the life track", () => {
  let root: Root;
  let host: HTMLElement;
  const W = 564; // the plot is 500 px wide, so a day of the hundred is 5
  const LEFT = 50;

  beforeEach(() => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(W);
    host = document.body.appendChild(document.createElement("div"));
    root = createRoot(host);
  });
  afterEach(() => {
    act(() => root.unmount());
    host.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  const draw = (data: Track) => act(() => root.render(<LifeTrack data={data} />));
  const plot = () => host.querySelector(".lifetrack__plot")!;
  /** The days of a path: the x of each of its points. */
  const xs = (path: string) =>
    [...host.querySelector(path)!.getAttribute("d")!.matchAll(/[ML]([\d.]+),/g)].map((m) => Number(m[1]));
  const pointAt = (type: string, x: number, pointerType = "mouse") =>
    act(() => {
      const e = new MouseEvent(type, { bubbles: true, clientX: x, clientY: 60 });
      Object.defineProperty(e, "pointerType", { value: pointerType });
      plot().dispatchEvent(e);
    });
  const tip = () => host.querySelector(".hm-tip")?.textContent ?? null;

  it("gives days without an element set their room on the axis", () => {
    draw(FELL);
    expect(xs(".lifetrack__line")).toEqual([0, 50, 450, 500].map((x) => LEFT + x));
  });

  it("has room for the altitudes of a craft that goes far, and the line starts after them", () => {
    draw({ ...FELL, points: [point("2026-01-01", 1_250), point("2026-04-11", 348_000)] });
    const labels = [...host.querySelectorAll<SVGTextElement>("svg text")].filter((t) => /^[\d,]+$/.test(t.textContent!));
    expect(labels.map((t) => t.textContent)).toContain("400,000");
    // a digit is 6.6 px wide
    for (const t of labels) expect(Number(t.getAttribute("x")) - 6.6 * t.textContent!.length).toBeGreaterThan(0);
    expect(xs(".lifetrack__line")[0]).toBeGreaterThan(Number(labels[0].getAttribute("x")));
  });

  it("shades from the perigee to the apogee, there and back", () => {
    draw(FELL);
    const there = [0, 50, 450, 500].map((x) => LEFT + x);
    expect(xs(".lifetrack__band")).toEqual([...there, ...there.reverse()]);
  });

  it("says in words what it shows", () => {
    draw(FELL);
    expect(host.querySelector("svg")!.getAttribute("aria-label")).toBe(
      "Mean altitude from January 1, 2026 to April 11, 2026: 500 km at first, 400 km at last, " +
        "at the lowest 400 km and at the highest 500 km.",
    );
  });

  it("reads out the day nearest to the pointer, until it leaves", () => {
    draw(FELL);
    expect(tip()).toBeNull();
    pointAt("pointermove", LEFT + 220); // in the gap, nearer to its beginning
    expect(tip()).toContain("2026-01-11");
    pointAt("pointermove", LEFT + 280);
    expect(tip()).toBe(
      "2026-04-01mean altitude 400.0 kmperigee 395.0 kmapogee 405.0 kmsemi-major axis 6,778.1 kmelement sets 2",
    );
    pointAt("pointerout", 0);
    expect(tip()).toBeNull();
  });

  it("keeps the day that a finger chose until it touches something else", () => {
    draw(FELL);
    pointAt("click", LEFT + 500, "touch");
    pointAt("pointerout", LEFT + 500, "touch");
    expect(tip()).toContain("2026-04-11");
    act(() => {
      document.body.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
    });
    expect(tip()).toBeNull();
  });

  it("reads out a day that has no altitude, without a mark on the line", () => {
    draw(FELL);
    pointAt("pointermove", LEFT + 475);
    expect(tip()).toContain("2026-04-06mean altitude —perigee");
    expect(host.querySelector(".lifetrack__cursor")).not.toBeNull();
    expect(host.querySelector(".lifetrack__dot")).toBeNull();
  });

  it("forgets the day of one satellite when another takes its place", () => {
    draw(FELL);
    pointAt("pointermove", LEFT + 500);
    draw({ ...FELL, points: [point("2026-05-01", 700), point("2026-05-03", 700)] });
    expect(tip()).toBeNull();
  });

  it("marks the only day there is", () => {
    draw({ norad_id: 7, span_days: 0, points: [point("2026-05-01", 700)] });
    expect(host.querySelector(".lifetrack__dot")!.getAttribute("cx")).toBe(String(LEFT + 250));
    expect(host.querySelector("svg")!.getAttribute("aria-label")).toBe("Mean altitude on May 1, 2026: 700 km.");
  });

  it("says so when there is no history", () => {
    draw({ norad_id: 7, span_days: 0, points: [] });
    expect(host.textContent).toContain("No daily orbit series on record");
  });
});

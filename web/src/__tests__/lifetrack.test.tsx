import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { altitudeTicks, dayLabels, LifeTrackFoot } from "../components/LifeTrack";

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

  it("names each month once, at its first day on record", () => {
    const days = ["2025-07-08", "2025-07-30", "2025-08-02", "2025-08-20", "2025-09-01", "2025-12-01", "2025-12-22"];
    const { ticks, label } = dayLabels(days);
    expect(ticks).toEqual(["2025-07-08", "2025-08-02", "2025-09-01", "2025-12-01"]);
    expect(ticks!.map(label)).toEqual(["Jul'25", "Aug'25", "Sep'25", "Dec'25"]);
  });

  it("names days when the track is short", () => {
    const { ticks, label } = dayLabels(["2026-12-01", "2026-12-20"]);
    expect(ticks).toBeUndefined();
    expect(label("2026-12-20")).toBe("Dec 20");
  });
});

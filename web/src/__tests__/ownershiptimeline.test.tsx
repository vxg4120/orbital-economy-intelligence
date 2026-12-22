import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { OwnershipSegment } from "../api/types";
import { OwnershipTimeline } from "../components/OwnershipTimeline";
import satelliteFixture from "../api/fixtures/satellite.json";

const sold = (satelliteFixture as unknown as Record<string, { ownership: OwnershipSegment[] }>)["45440"].ownership;
const draw = (segments: OwnershipSegment[], gone?: Parameters<typeof OwnershipTimeline>[0]["gone"]) =>
  renderToStaticMarkup(<OwnershipTimeline segments={segments} gone={gone} />);

describe("OwnershipTimeline", () => {
  it("keeps room above the track for the tag of a transfer, and only then", () => {
    // The tag hangs 24px over its track. Without the room the rule under the panel's title ran
    // through the words, on every satellite that ever changed owner.
    expect(sold).toHaveLength(2);
    expect(draw(sold)).toContain("⤳ transfer 2023-09-28");
    expect(draw(sold)).toContain('class="tl-row tl-row--tagged"');
    expect(draw([sold[0]])).toContain('class="tl-row"');
    expect(draw([sold[0]])).not.toContain("tl-row--tagged");
  });

  it("says since when the owner of today has it where the full dates do not fit", () => {
    const short = [...draw(sold).matchAll(/tl-seg__range-short">([^<]*)</g)].map((m) => m[1]);
    expect(short).toEqual(["2020 → 2023", "since 2023"]);
  });

  /** NASA "to the present" stood on the pages of satellites that came down in the sixties. */
  describe("of a satellite that is out of orbit", () => {
    const nasa: OwnershipSegment[] = [{ ...sold[1], valid_from: "1966-12-22" }];
    const text = (html: string) => html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
    it("ends on the day it left", () => {
      const html = draw(nasa, { date: "1988-06-17", said: "1988-06-17" });
      expect(text(html)).toBe("owner Eutelsat 1966-12-22 → 1988-06-17 1966 → 1988 1966 1988");
      expect(html).not.toContain("is-current");
      expect(html).toContain("Eutelsat · 1966-12-22 → 1988-06-17 · source");
    });
    it("gives that day as exactly as the catalogs do, or says that nobody knows it", () => {
      expect(text(draw(nasa, { date: "1988-06-01", said: "June 1988" }))).toContain("1966-12-22 → June 1988");
      const unknown = text(draw(nasa, { date: null, said: "day unknown" }));
      expect(unknown).toBe("owner Eutelsat 1966-12-22 → day unknown from 1966 1966 day unknown");
    });
    it("keeps an owner that came later on the bar", () => {
      const late = draw(sold, { date: "2021-01-01", said: "2021-01-01" });
      const [left] = [...late.matchAll(/tl-seg" style="left:([\d.]+)%/g)].map((m) => Number(m[1])).slice(-1);
      expect(left).toBeLessThan(100);
      expect(text(late)).toContain("⤳ transfer 2023-09-28");
    });
  });
});

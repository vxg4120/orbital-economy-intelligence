import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { OwnershipSegment } from "../api/types";
import { OwnershipTimeline } from "../components/OwnershipTimeline";
import satelliteFixture from "../api/fixtures/satellite.json";

const sold = (satelliteFixture as unknown as Record<string, { ownership: OwnershipSegment[] }>)["45440"].ownership;
const draw = (segments: OwnershipSegment[]) => renderToStaticMarkup(<OwnershipTimeline segments={segments} />);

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
});

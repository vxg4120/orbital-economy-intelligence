import { describe, expect, it } from "vitest";
import type { GoldSatelliteEvidence } from "../api/types";
import { buildCanonicalMap, claimsDisagree } from "../lib/reviewStrata";

/** What the grid asks: does SATCAT's value contradict GCAT's? */
function disagree(attribute: string, satcat: string, gcat: string, block: Partial<GoldSatelliteEvidence> = {}) {
  const assertions = [
    { attribute, source: "satcat", value: satcat, observed_at: "2026-07-08" },
    { attribute, source: "gcat", value: gcat, observed_at: "2026-07-08" },
  ];
  const ev = { assertions, ...block } as unknown as GoldSatelliteEvidence;
  const claims = new Map(assertions.map((a) => [a.source, a.value]));
  return claimsDisagree(ev, attribute, claims, buildCanonicalMap(ev));
}

describe("claimsDisagree follows the conflict badge of the satellite's own card", () => {
  it.each([
    ["status", "D", "R", false], // both decayed
    ["status", "D", "R?", false], // GCAT's mark of doubt changes no meaning
    ["status", "+", "O", false], // "in orbit" says nothing about whether it works
    ["status", "-", "D", true],
    ["object_type", "PAY", "P ------C", false],
    ["object_type", "R/B", "C M", true],
    ["name", "STARLINK-30042", "Starlink 30042", false],
    ["name", "SL-6 R/B", "BOZ", true],
    ["decay_date", "1966-12-22", "1966 Dec 22", false],
    ["decay_date", "1988-05-28", "1988 May", false], // known to the month
    ["decay_date", "1988-05-28", "1965?", true],
    ["decay_date", "2024-08-14", "1982 Nov 10", true],
    ["owner", "US", "NROC/CIA", false], // a country and a company
  ])("%s: %s beside %s", (attribute, satcat, gcat, expected) => {
    expect(disagree(attribute, satcat, gcat)).toBe(expected);
  });

  it("compares the owners where the case names the operator behind SATCAT's code", () => {
    const owner_dispute = {
      satcat_code: "EUTE", satcat_operator: "Eutelsat",
      gcat_code: "SAMX", gcat_operator: "Satelites Mexicanos SA de CV",
    };
    expect(disagree("owner", "EUTE", "SAMX", { owner_dispute })).toBe(true);
  });
});

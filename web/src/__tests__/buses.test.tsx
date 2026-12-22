import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { MethodologyPanel, MonthlyRecord, ReceiptsCohort } from "../views/Buses";
import type { BusMethodology, BusSnapshot } from "../api/types";
import methodologyFixture from "../api/fixtures/bus_methodology.json";

const month = (snapshot_month: string, fleet_total: number): BusSnapshot => ({
  snapshot_month,
  display_name: "SpaceX",
  metrics: { fleet_total, fleet_on_orbit: fleet_total, station_keeping_share_pct: 85 },
  methodology_version: "1.10",
  created_at: `${snapshot_month}T07:12:00+00:00`,
});

/** SpaceX's fleet read 12,835 for five months and 13,665 in December 2026, with nothing on the
    page to say that the earlier months lacked GCAT's second file. */
describe("MonthlyRecord", () => {
  it("marks the months without GCAT's second file and says what they leave out", () => {
    const html = renderToStaticMarkup(
      <MonthlyRecord
        snapshots={[
          month("2026-07-01", 12835),
          month("2026-11-01", 12835),
          month("2026-12-01", 13665),
        ]}
      />,
    );
    expect(html).toContain("<td class=\"num\">2026-07-01*</td>");
    expect(html).toContain("<td class=\"num\">2026-11-01*</td>");
    expect(html).toContain("<td class=\"num\">2026-12-01</td>");
    expect(html).toContain("leave out satellites cataloged from number 100000 on");
    expect(html).toContain("not loaded here until 14 November 2026");
  });
  it("prints no note when every listed month is complete", () => {
    const html = renderToStaticMarkup(
      <MonthlyRecord snapshots={[month("2026-12-01", 13665), month("2027-01-01", 13900)]} />,
    );
    expect(html).toContain("<td class=\"num\">2027-01-01</td>");
    expect(html).not.toContain("*");
    expect(html).not.toContain("100000");
  });
});

/** Since methodology v1.11 most manufacturers have no time to operational. Its receipts then
    showed the table's header over nothing. */
describe("ReceiptsCohort", () => {
  const cohort = "LEO payloads tracked from launch to arrival";
  it("says that no satellite counts when the table is empty", () => {
    const html = renderToStaticMarkup(<ReceiptsCohort total={0} cohort={cohort} />);
    expect(html).toContain("No satellites in this cohort");
    expect(html).toContain(`Cohort: ${cohort}.`);
  });
  it("names only the cohort when there are rows", () => {
    const html = renderToStaticMarkup(<ReceiptsCohort total={56} cohort={cohort} />);
    expect(html).toContain(`Cohort: ${cohort}.`);
    expect(html).not.toContain("No satellites");
  });
});

describe("MethodologyPanel", () => {
  it("shows its definitions and limitations whole, not in a box that scrolls", () => {
    // .results is 620px high at most, which is right for search results. On a phone the last
    // definitions and the end of a limitation were out of sight, with nothing to say so.
    const m = methodologyFixture as BusMethodology;
    const lists = [...renderToStaticMarkup(<MethodologyPanel m={m} />).matchAll(/<ul class="([^"]*)"/g)];
    expect(lists.map((l) => l[1])).toEqual(["results results--whole", "results results--whole"]);
  });
});

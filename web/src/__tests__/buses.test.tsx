import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";
import { getBus } from "../api/client";
import { BusPage, MethodologyPanel, MonthlyRecord, ReceiptsCohort, ReceiptsTable } from "../views/Buses";
import type { BusDetail, BusMethodology, BusProvenanceResponse, BusSnapshot } from "../api/types";
import detailFixture from "../api/fixtures/bus_detail.json";
import methodologyFixture from "../api/fixtures/bus_methodology.json";
import provenanceFixture from "../api/fixtures/bus_provenance.json";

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

/** The last figure of a row stood under "Value", which said neither what it is nor its unit, and for
    the fleet it was the status a second time, as a word in capitals. */
describe("ReceiptsTable", () => {
  const { rows } = provenanceFixture as unknown as BusProvenanceResponse;
  const table = (metric: string, value: string | number | null) => {
    const html = renderToStaticMarkup(
      <StaticRouter location="/buses/spx">
        <ReceiptsTable metric={metric} rows={[{ ...rows[1], value }]} />
      </StaticRouter>,
    );
    const cells = (tag: string) =>
      [...html.matchAll(new RegExp(`<${tag}[^>]*>(.*?)</${tag}>`, "g"))].map((m) => m[1].replace(/<[^>]+>/g, ""));
    return { heads: cells("th"), cells: cells("td") };
  };
  it("gives the fleet no second status", () => {
    const { heads, cells } = table("fleet", "DECAYED");
    expect(heads).toEqual(["Satellite", "NORAD", "Status", "Source row"]);
    expect(cells).not.toContain("DECAYED");
  });
  it("says what the figure of the other metrics is", () => {
    const { heads, cells } = table("lifetime", 173);
    expect(heads[3]).toBe("Days in orbit");
    expect(cells[3]).toBe("173");
    expect(table("station_keeping", 0.042).heads[3]).toBe("Altitude spread, km");
    expect(table("tto", null).cells[3]).toBe("—");
  });
});

/** The head of a page said "HEC" and no more. And where a company and a bus have one slug, nothing on
    the page of the one led to the other: the plain address opens the company, whichever was meant. */
describe("BusPage", () => {
  const spacex = Object.values(detailFixture as unknown as Record<string, BusDetail>)[0];
  const head = (more: Partial<BusDetail>) => {
    const html = renderToStaticMarkup(
      <StaticRouter location="/buses/spx">
        <BusPage detail={{ ...spacex, ...more }} slug="spx" kind="manufacturer" board="/buses" />
      </StaticRouter>,
    );
    return /<header class="vhead">.*?<\/header>/s.exec(html)![0];
  };
  it("gives a company's full name where the answer has one", () => {
    const full = "Space Exploration Technologies & Co";
    expect(head({ full_name: full })).toContain("<span>Space Exploration Technologies &amp; Co</span>");
    expect(head({ full_name: null })).toBe(head({}));
  });
  it("says of a maker that nobody names that it is no company", () => {
    const named = (name: string) => head({ benchmark: { ...spacex.benchmark, name } });
    expect(named("Unknown (US)")).toContain("GCAT lists the maker of these satellites as unknown.");
    expect(named("Unknown Worlds")).not.toContain("GCAT lists");
  });
  it("leads to what else has its slug", () => {
    expect(head({})).not.toContain("its own page");
    const other = { slug: "spx", name: "SPX", fleet_total: 3 };
    expect(head({ also_exists_as: { ...other, kind: "bus" } })).toContain(
      'The bus model <a href="/buses/spx?kind=bus">SPX</a> has its own page.',
    );
    expect(head({ kind: "bus", also_exists_as: { ...other, kind: "manufacturer" } })).toContain(
      'The manufacturer <a href="/buses/spx?kind=manufacturer">SPX</a> has its own page.',
    );
  });
});

/** The API has the methodology at /api/buses/methodology, and its page fell over that. */
it("has no cohort by the name of methodology", async () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  try {
    await expect(getBus("methodology")).rejects.toMatchObject({ status: 404, message: /^404 / });
    expect(fetch).not.toHaveBeenCalled();
  } finally {
    vi.unstubAllGlobals();
  }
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

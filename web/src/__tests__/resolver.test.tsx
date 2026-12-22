import { afterEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";
import type { SatelliteSummary } from "../api/types";
import { AssertionLine, ResultsList, hitsLabel } from "../views/Resolver";

const noop = () => {};
const row: SatelliteSummary = {
  satellite_id: 44713,
  norad_id: 44713,
  cospar_id: "2019-074A",
  canonical_name: "Starlink V1.0-L1-01",
  object_type: "PAYLOAD",
  launch_date: "2019-11-11",
  decay_date: "2024-10-02",
  operator_name: "SpaceX",
  canonical_status: "DECAYED",
};
const render = (props: Partial<Parameters<typeof ResultsList>[0]>) =>
  renderToStaticMarkup(
    <StaticRouter location="/resolver">
      <ResultsList
        debounced=""
        loading={false}
        error={null}
        reload={noop}
        results={[]}
        activeId={null}
        onPick={noop}
        {...props}
      />
    </StaticRouter>,
  );

/** The result panel's three states: a failed search keeps a Retry, a fruitless one echoes the
    query and brings the examples back, and an empty box shows the examples alone. */
describe("ResultsList", () => {
  it("offers Retry when the search failed", () => {
    const html = render({ debounced: "star", error: "Failed to fetch" });
    expect(html).toContain("Signal lost");
    expect(html).toContain(">Retry<");
  });
  it("echoes a query that matched nothing and restores the examples", () => {
    const html = render({ debounced: "zzzzqqq" });
    expect(html).toContain('No matches for <q class="state__q">zzzzqqq</q>');
    expect(html).toContain('class="example-list"');
  });
  it("shows the examples alone while the box is empty", () => {
    const html = render({ debounced: "" });
    expect(html).toContain("Try an example");
    expect(html).not.toContain("No matches");
  });
  it("offers no example that only the offline data holds", () => {
    const html = render({ debounced: "" });
    expect(html).toContain('href="/resolver/10321"');
    expect(html).not.toContain("/resolver/900001");
  });
  it("says by which other name a row was found", () => {
    const html = render({ debounced: "starlink 1007", results: [{ ...row, matched_name: "STARLINK-1007" }] });
    expect(html).toContain("Starlink V1.0-L1-01");
    expect(html).toContain("also cataloged as STARLINK-1007");
  });
  it("adds no other name when the shown one matched, or when an older API does not say", () => {
    for (const results of [[{ ...row, matched_name: null }], [row]]) {
      expect(render({ debounced: "starlink", results })).not.toContain("also cataloged as");
    }
  });
});

/** The search stops at 20 rows. Printed as "20 hits", that read as a count of the whole catalog,
    which holds more than 11,000 Starlink satellites. */
describe("hitsLabel", () => {
  const found = (n: number, truncated?: boolean) => ({ results: Array(n).fill(row), truncated });
  it("does not pass the length of a cut list off as a count", () => {
    expect(hitsLabel(found(20, true))).toBe("20+ hits, showing the first 20");
  });
  it("counts a list that is whole", () => {
    expect(hitsLabel(found(20, false))).toBe("20 hits");
    expect(hitsLabel(found(1, false))).toBe("1 hit");
    expect(hitsLabel(found(0, false))).toBe("0 hits");
  });
  it("says nothing before there is an answer", () => {
    expect(hitsLabel(null)).toBe("");
  });
});

/** GCAT's date is the end of a phase of the object's history. Under a docking or a transfer it
    is not a decay date, and the claims grid has to say so beside the value, because the row
    sits under the heading "decay_date". */
describe("AssertionLine", () => {
  const claim = { attribute: "decay_date", source: "gcat", value: "2015 Feb 18", observed_at: "2026-11-13T19:10:38Z" };
  it("says that a phase-end date is not a decay", () => {
    const html = renderToStaticMarkup(<AssertionLine a={{ ...claim, phase_end: true }} />);
    expect(html).toContain("2015 Feb 18");
    expect(html).toContain("end of a phase, not a decay");
  });
  it("says that a decay date was not used when the object was tracked after it", () => {
    const html = renderToStaticMarkup(<AssertionLine a={{ ...claim, value: "2026 May  7 1041", tracked_after: true }} />);
    expect(html).toContain("2026 May  7 1041");
    expect(html).toContain("not used: tracked in orbit after this date");
    expect(html).not.toContain("end of a phase");
  });
  it("adds nothing to a claim that is a decay date", () => {
    const html = renderToStaticMarkup(<AssertionLine a={claim} />);
    expect(html).toContain("2015 Feb 18");
    expect(html).not.toContain("end of a phase");
    expect(html).not.toContain("not used");
  });
});

/** Offline, the search follows the API's rules (api/routers/satellites.py) over the fixtures. */
describe("the offline search", () => {
  afterEach(() => vi.unstubAllEnvs());
  const offline = async () => {
    vi.stubEnv("VITE_API_MOCK", "1");
    vi.resetModules();
    return import("../api/client");
  };

  it("finds a satellite by any of its names, hyphens, spaces and case aside", async () => {
    const { searchSatellites } = await offline();
    const find = async (q: string) =>
      (await searchSatellites(q)).results.map((r) => [r.satellite_id, r.matched_name]);
    expect(await find("voyager 1")).toEqual([[10321, "VOYAGER 1"]]);
    expect(await find("Voyager77 2")).toEqual([[10321, null]]);
    expect(await find("oneweb 0037")).toEqual([[45440, "ONEWEB-0037"]]);
    expect(await find("usa-116")).toEqual([[23728, "USA 116"]]);
    expect(await find("10321")).toEqual([[10321, null]]);
    expect(await find("1977-084a")).toEqual([[10321, null]]);
    expect(await find("-")).toEqual([]);
  });
  it("puts an exact name before the start of a name, and that before the rest", async () => {
    const { searchSatellites } = await offline();
    const names = (await searchSatellites("intelsat")).results.map((r) => r.canonical_name);
    expect(names).toEqual(["INTELSAT 701", "INTELSAT I (EARLY BIRD)"]);
    expect((await searchSatellites("early bird")).results[0]).toMatchObject({
      satellite_id: 1317,
      matched_name: "Early Bird",
    });
    expect((await searchSatellites("intelsat")).truncated).toBe(false);
  });
  it("offers the object that only the fixtures hold", async () => {
    await offline();
    const { ResultsList: Offline } = await import("../views/Resolver");
    const html = renderToStaticMarkup(
      <StaticRouter location="/resolver">
        <Offline debounced="" loading={false} error={null} reload={noop} results={[]} activeId={null} onPick={noop} />
      </StaticRouter>,
    );
    expect(html).toContain('href="/resolver/900001"');
  });
});

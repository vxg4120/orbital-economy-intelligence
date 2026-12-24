import { afterEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";
import type { SatelliteSummary } from "../api/types";
import {
  AssertionLine,
  BuiltBy,
  ResultsList,
  collapseStatusHistory,
  hitsLabel,
  reentryPrediction,
} from "../views/Resolver";
import { decayDate } from "../lib/stories";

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
        q=""
        found={null}
        loading={false}
        error={null}
        reload={noop}
        activeId={null}
        to={(id) => `/resolver/${id}?q=star`}
        {...props}
      />
    </StaticRouter>,
  );

/** The result panel's three states: a failed search keeps a Retry, a fruitless one echoes the
    query and brings the examples back, and an empty box shows the examples alone. */
describe("ResultsList", () => {
  it("offers Retry when the search failed", () => {
    const html = render({ q: "star", error: "Failed to fetch" });
    expect(html).toContain("Signal lost");
    expect(html).toContain(">Retry<");
  });
  it("echoes a query that matched nothing and restores the examples", () => {
    const html = render({ q: "zzzzqqq", found: { q: "zzzzqqq", results: [] } });
    expect(html).toContain('No matches for <q class="state__q">zzzzqqq</q>');
    expect(html).toContain('class="example-list"');
  });
  it("shows the examples alone while the box is empty", () => {
    // also in the moment in which the hits of the last search are still there
    for (const found of [null, { q: "star", results: [row] }]) {
      const html = render({ q: "", found });
      expect(html).toContain("Try an example");
      expect(html).not.toMatch(/No matches|result-row/);
    }
  });
  it("offers no example that only the offline data holds", () => {
    const html = render({ q: "" });
    expect(html).toContain('href="/resolver/10321"');
    expect(html).not.toContain("/resolver/900001");
  });
  it("says by which other name a row was found", () => {
    const q = "starlink 1007";
    const html = render({ q, found: { q, results: [{ ...row, matched_name: "STARLINK-1007" }] } });
    expect(html).toContain("Starlink V1.0-L1-01");
    expect(html).toContain("also cataloged as STARLINK-1007");
  });
  it("adds no other name when the shown one matched, or when an older API does not say", () => {
    for (const results of [[{ ...row, matched_name: null }], [row]]) {
      const html = render({ q: "starlink", found: { q: "starlink", results } });
      expect(html).toContain("Starlink V1.0-L1-01");
      expect(html).not.toContain("also cataloged as");
    }
  });
  it("says of what it shows which search it answers, and dims it while the next one is on its way", () => {
    const next = { q: "starl", loading: true };
    const none = render({ ...next, found: { q: "stax", results: [] } });
    expect(none).toContain('<div class="reloading" aria-busy="true">');
    expect(none).toContain('No matches for <q class="state__q">stax</q>');
    const some = render({ ...next, found: { q: "star", results: [row] } });
    expect(some).toContain('<div class="reloading" aria-busy="true"><ul class="results">');
    expect(render({ q: "star", found: { q: "star", results: [row] } })).toContain('<div><ul class="results">');
  });
  it("keeps the room of a full list on a phone, and less above a card", () => {
    const lines = (html: string) => html.match(/class="skeleton"/g)!.length;
    expect(lines(render({ q: "star", loading: true }))).toBe(13);
    // also before the search has begun: nothing is known of its hits yet
    expect(lines(render({ q: "star" }))).toBe(13);
    expect(lines(render({ q: "star", loading: true, activeId: 1 }))).toBe(4);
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

/** The status is written down again every night, so the station's history held 124 rows that all
    said ACTIVE, and the orbit under them was three screens away. */
describe("collapseStatusHistory", () => {
  const night = (status: string, day: string, source = "satcat") => ({
    canonical_status: status,
    observed_at: `${day}T19:10:11.947856+00:00`,
    source,
  });
  it("folds nights that say the same into one entry", () => {
    const day = (n: number) => new Date(Date.UTC(2026, 6, 8 + n)).toISOString().slice(0, 10);
    const nights = Array.from({ length: 123 }, (_, n) => night("ACTIVE", day(n)));
    expect(collapseStatusHistory([...nights, night("ACTIVE", "2026-12-21")].reverse())).toEqual([
      { status: "ACTIVE", source: "satcat", first: "2026-07-08", last: "2026-12-21" },
    ]);
  });
  it("keeps every change, the newest first, whatever the order of the rows", () => {
    const rows = [
      night("DECAYED", "2026-10-05"),
      night("ACTIVE", "2026-10-01"),
      night("ACTIVE", "2026-10-03"),
      night("DECAYED", "2026-10-04"),
      night("ACTIVE", "2026-10-02"),
    ];
    expect(collapseStatusHistory(rows)).toEqual([
      { status: "DECAYED", source: "satcat", first: "2026-10-04", last: "2026-10-05" },
      { status: "ACTIVE", source: "satcat", first: "2026-10-01", last: "2026-10-03" },
    ]);
  });
  it("keeps a status that came back, and one that another catalog took over", () => {
    const rows = [
      night("ACTIVE", "2026-10-01"),
      night("UNKNOWN", "2026-10-02"),
      night("ACTIVE", "2026-10-03"),
      night("ACTIVE", "2026-10-04", "gcat"),
    ];
    expect(collapseStatusHistory(rows).map((s) => `${s.status} ${s.source}`)).toEqual([
      "ACTIVE gcat",
      "ACTIVE satcat",
      "UNKNOWN satcat",
      "ACTIVE satcat",
    ]);
  });
});

/** tests/test_entity_head.py pins the page head's sentence to the same words. */
describe("reentryPrediction", () => {
  const prediction = { predicted_date: "2027-01-05", msg_epoch: "2026-12-16T23:30:00+00:00" };
  it("gives the day and how old the prediction is", () => {
    expect(reentryPrediction(prediction, "2026-12-22")).toBe(
      "Space-Track predicts reentry on January 5, 2027 (prediction issued December 16).",
    );
    expect(reentryPrediction({ ...prediction, msg_epoch: null }, "2026-12-22")).toBe(
      "Space-Track predicts reentry on January 5, 2027.",
    );
  });
  it("stands until the day is over", () => {
    expect(reentryPrediction(prediction, "2027-01-05")).toContain("January 5");
    expect(reentryPrediction(prediction, "2027-01-06")).toBeNull();
  });
  it("is silent about an object nobody expects down, and with an older API", () => {
    expect(reentryPrediction(null, "2026-12-22")).toBeNull();
    expect(reentryPrediction(undefined, "2026-12-22")).toBeNull();
  });
});

/** GCAT knows some dates only to the month or the year ("2023?"). The first day of it is how the
    database keeps them, and no catalog names that day. */
describe("decayDate", () => {
  it("is as exact as the catalog", () => {
    expect(decayDate({ decay_date: "2023-01-01", decay_precision: "year" })).toBe("2023");
    expect(decayDate({ decay_date: "1966-06-01", decay_precision: "month" })).toBe("June 1966");
    expect(decayDate({ decay_date: "2024-10-02", decay_precision: "day" })).toBe("2024-10-02");
  });
  it("is the date alone when an older API does not say, and a dash without one", () => {
    expect(decayDate({ decay_date: "2024-10-02" })).toBe("2024-10-02");
    expect(decayDate({ decay_date: null, decay_precision: null })).toBe("—");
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
  it("says what a code stands for, behind the code itself", () => {
    const line = (value: string, meaning?: string | null) =>
      renderToStaticMarkup(<AssertionLine a={{ ...claim, attribute: "status", value, meaning }} />);
    // read aloud and copied, it was "Oin orbit"
    expect(line("O", "in orbit")).toContain('>O <span class="assert-mean">in orbit</span>');
    expect(line("ONEWEB", null)).not.toContain("assert-mean");
    expect(line("O")).not.toContain("assert-mean"); // an older API
  });
});

/** From a satellite to the figures of the company that built it. */
describe("BuiltBy", () => {
  const built = { maker: "SpaceX", maker_slug: "spx", maker_uncertain: false, bus: "Starlink V1.5", bus_slug: "starlink-v1-5", bus_uncertain: false };
  const text = (b: typeof built | Record<string, unknown>) => {
    const html = renderToStaticMarkup(<StaticRouter location="/resolver/1"><BuiltBy built={{ ...built, ...b }} /></StaticRouter>);
    return [html.replace(/<[^>]*>/g, "|").replace(/\|+/g, "|"), [...html.matchAll(/href="([^"]*)"/g)].map((m) => m[1])];
  };
  it("links the maker and the bus to their pages", () => {
    expect(text({})).toEqual(["|SpaceX|on |Starlink V1.5|", ["/buses/spx?kind=manufacturer", "/buses/starlink-v1-5?kind=bus"]]);
  });
  // "Built by Lockheed Martin" stood under a satellite of 1965, and that company began in 1995
  it("names the company that built it, and the one the bus pages count it under", () => {
    const group = { maker: "Lockheed Martin", maker_slug: "lm", maker_unit: "Lockheed" };
    expect(text(group)).toEqual([
      "Lockheed|counted under |Lockheed Martin|on |Starlink V1.5|",
      ["/buses/lm?kind=manufacturer", "/buses/starlink-v1-5?kind=bus"],
    ]);
    expect(text({ ...group, maker_uncertain: true })[0]).toMatch(/^Lockheed, uncertain in GCAT\|counted/);
    expect(text({ maker_unit: null })[0]).toBe("|SpaceX|on |Starlink V1.5|");
  });
  it("says what GCAT is unsure of, and leaves out what it does not name", () => {
    expect(text({ maker_uncertain: true, bus: null, bus_slug: null })[0]).toBe("|SpaceX|, uncertain in GCAT");
    expect(text({ maker: null, maker_slug: null, bus_uncertain: true })[0]).toBe("|Starlink V1.5|, uncertain in GCAT|");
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
  it("puts what came down behind the rest where that is asked for", async () => {
    const { searchSatellites } = await offline();
    const find = async (q: string, inOrbitFirst: boolean) =>
      (await searchSatellites(q, inOrbitFirst)).results.map((r) => r.canonical_name);
    // "Orbcomm FM16" is down, and the letters are in the middle of the other names
    expect((await find("o", false)).indexOf("Orbcomm FM16")).toBe(2);
    expect((await find("o", true)).pop()).toBe("Orbcomm FM16");
  });
  it("puts only the first with exactly that name before what is up, and none when one of them is", async () => {
    const file = "../api/fixtures/search.json";
    const [any] = (await import("../api/fixtures/search.json")).default.results;
    const find = async (q: string, down: (string | null)[]) => {
      const names = ["SL-3 R/B", "SL-3 R/B", "SL-3 R/B(2)", "AN SL-3 R/B"];
      const results = names.map((canonical_name, i) => ({
        ...any, satellite_id: i + 1, canonical_name, decay_date: down[i],
      }));
      vi.doMock(file, () => ({ default: { results, truncated: false } }));
      const { searchSatellites } = await offline();
      return (await searchSatellites(q, true)).results.map((r) => r.satellite_id);
    };
    try {
      const three = ["1970-01-01", "1971-01-01", "1972-01-01", null];
      expect(await find("sl-3 r/b", three)).toEqual([1, 4, 2, 3]);
      expect(await find("sl-3 r/b", ["1970-01-01", null, "1972-01-01", null])).toEqual([2, 4, 1, 3]);
      expect(await find("sl-3", three)).toEqual([4, 1, 2, 3]);
    } finally {
      vi.doUnmock(file);
    }
  });
  it("offers the object that only the fixtures hold", async () => {
    await offline();
    const { ResultsList: Offline } = await import("../views/Resolver");
    const html = renderToStaticMarkup(
      <StaticRouter location="/resolver">
        <Offline q="" found={null} loading={false} error={null} reload={noop} activeId={null} to={String} />
      </StaticRouter>,
    );
    expect(html).toContain('href="/resolver/900001"');
  });
  it("has the card's new fields in every detail", async () => {
    const { getSatellite } = await offline();
    for (const id of [45440, 1317, 23728, 900001, 10321, 33591, 25417, 77]) {
      const d = await getSatellite(id);
      expect(d, `satellite ${id}`).toMatchObject({ other_names: expect.any(Array) });
      expect(d).toHaveProperty("reentry_prediction");
      expect(d.satellite.decay_precision ?? null).toBe(d.satellite.decay_date ? "day" : null);
    }
    expect((await getSatellite(10321)).other_names).toEqual(["VOYAGER 1"]);
    expect(reentryPrediction((await getSatellite(44713)).reentry_prediction)).toContain("predicts reentry");
  });
});

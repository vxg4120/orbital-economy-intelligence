// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { IngestRun, Stats } from "../api/types";
import methodology from "../api/fixtures/bus_methodology.json";
import statsFixture from "../api/fixtures/stats.json";
import { Colophon } from "../components/Colophon";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let stats: Stats | Promise<Stats>;
vi.mock("../api/client", () => ({ getStats: () => Promise.resolve(stats) }));

let host: HTMLDivElement;
let root: Root;
let mounts = 0;
const footer = async (over: Partial<Stats> | Promise<Stats>) => {
  stats = over instanceof Promise ? over : { ...(statsFixture as unknown as Stats), ...over };
  // a new key each time: it loads once per mount
  await act(async () => root.render(<Colophon key={++mounts} />));
  return host.textContent!;
};
beforeEach(() => {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

const run = (source: string, endpoint: string, status: string, day: string): IngestRun => ({
  source,
  endpoint,
  status,
  finished_at: `${day}T19:10:00Z`,
  rows_ingested: status === "ok" ? 1 : 0,
});
const catalog = [
  run("celestrak", "satcat_bulk", "ok", "2026-12-12"),
  run("gcat", "gcat_satcat", "ok", "2026-12-12"),
];

/** Google's newer translator takes inline boxes in a row for one text, and wrote half of the line twice. */
it("is a row of boxes, each with a text of its own", async () => {
  await footer({});
  expect([...host.querySelector(".colophon")!.children].map((part) => part.tagName)).toEqual(Array(5).fill("DIV"));
});

/** Audit 2026-12-22: the line closing every view took the newest run of any kind, so a night on
    which every pull failed still said "refreshed" with that night's date. */
describe("the refreshed date", () => {
  it("is the last good catalog pull, whatever ran or failed since", async () => {
    const failed = [
      run("celestrak", "satcat_bulk", "error", "2026-12-21"),
      run("gcat", "gcat_satcat", "skipped_fresh", "2026-12-21"),
    ];
    expect(await footer({ as_of: "2026-12-12", ingest_runs: [...catalog, ...failed] })).toContain(
      "refreshed 2026-12-12",
    );
  });
  it("is not moved by a good pull of something else", async () => {
    const weather = run("celestrak", "space_weather", "ok", "2026-12-21");
    expect(await footer({ as_of: "2026-12-12", ingest_runs: [...catalog, weather] })).toContain(
      "refreshed 2026-12-12",
    );
  });
  it("is left open when no catalog has been pulled", async () => {
    const failed = run("celestrak", "satcat_bulk", "error", "2026-12-21");
    expect(await footer({ as_of: null, ingest_runs: [failed] })).toContain("refreshed —");
  });
  it("falls back to the ledger for an API that does not send as_of yet", async () => {
    expect(await footer({ as_of: undefined, ingest_runs: catalog })).toContain("refreshed 2026-12-12");
    expect(await footer({ as_of: undefined, ingest_runs: [] })).toContain("refreshed —");
  });
});

/** On a phone the lines broke elsewhere once the two were known, and the footer moved. */
it("keeps the room of the version and the date until they are known, or known not to be had", async () => {
  const known = await footer({ as_of: "2026-12-12", bus_methodology: "1.11" });
  const ahead = await footer(new Promise(() => {}));
  expect(ahead).toContain("bus benchmark methodology v·.··refreshed ····-··-··sources:");
  expect(ahead.length).toBe(known.length);
  expect(await footer(Promise.reject(new Error("Failed to fetch")))).toContain(
    "bus benchmark methodology v—refreshed —sources:",
  );
});

describe("the sources", () => {
  const links = () =>
    [...host.querySelectorAll<HTMLAnchorElement>("a")].map((a) => [a.textContent, a.getAttribute("href")]);
  it("link to where the data comes from, from the first paint on", async () => {
    stats = statsFixture as unknown as Stats;
    act(() => root.render(<Colophon />));
    for (const link of [
      ["Space-Track", "https://www.space-track.org"],
      ["GCAT", "https://planet4589.org/space/gcat"],
      ["CelesTrak", "https://celestrak.org/"],
      ["FCC", "https://licensing.fcc.gov"],
      ["SatNOGS", "https://db.satnogs.org"],
    ]) {
      expect(links()).toContainEqual(link);
    }
    await act(async () => {});
  });
  it("carry the credit and the licence their owners ask for", async () => {
    const t = await footer({});
    expect(t).toContain("GCAT, Jonathan C. McDowell, CC-BY 4.0");
    expect(t).toContain("SatNOGS, CC BY-SA 4.0");
    // a line of the phone's footer started with SatNOGS' comma
    const satnogs = links().findIndex(([name]) => name === "SatNOGS");
    const kept = host.querySelectorAll("a")[satnogs].parentElement!;
    expect([kept.textContent, kept.style.whiteSpace]).toEqual(["SatNOGS,", "nowrap"]);
  });
  it("say whose methodology and which version the first line gives, and open it as a page", async () => {
    expect(await footer({ bus_methodology: "1.4" })).toContain("bus benchmark methodology v1.4");
    // an API that does not send it yet
    expect(await footer({ bus_methodology: undefined })).toContain("bus benchmark methodology v—");
    // the link opened the raw JSON of the API
    expect(links()).toContainEqual(["bus benchmark methodology", methodology.doc_url]);
  });
  it("open beside the page, without telling the other site where the reader was", async () => {
    await footer({});
    for (const a of host.querySelectorAll("a")) {
      expect(a.target).toBe("_blank");
      expect(a.rel).toBe("noreferrer");
    }
  });
});

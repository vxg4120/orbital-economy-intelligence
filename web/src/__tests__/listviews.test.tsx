// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation, useNavigate, type NavigateFunction } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import busDetail from "../api/fixtures/bus_detail.json";
import busReceipts from "../api/fixtures/bus_provenance.json";
import busBoard from "../api/fixtures/buses.json";
import { CONFLICT_TABS } from "../lib/conflicts";
import { Buses } from "../views/Buses";
import { Conflicts } from "../views/Conflicts";
import { Filings } from "../views/Filings";
import { Review } from "../views/Review";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

/** What the bus page asked the API for: boards by group, sort and offset, details by slug and kind. */
const asked = vi.hoisted(() => ({
  boards: [] as unknown[][],
  details: [] as unknown[][],
  records: [] as unknown[][],
  wait: "" as "" | "boards" | "details" | "history",
  /** the receipts asked for: each comes when its turn is called, and else never */
  receipts: [] as (() => void)[],
  /** what the board, and the cohort that is opened, have in place of the usual */
  board: {} as object,
  detail: {} as Record<string, unknown>,
}));

// Lists of the live site's length, one numbered row at a time.
vi.mock("../api/client", async (original) => {
  const never = () => new Promise(() => {});
  const page = (total: number, row: (n: number) => object, limit: number, offset: number) => ({
    total,
    rows: Array.from({ length: Math.max(0, Math.min(limit, total - offset)) }, (_, i) => row(offset + i + 1)),
  });
  const list = (total: number, row: (n: number) => object) => async (limit: number, offset: number) =>
    page(total, row, limit, offset);
  const conflict = (n: number) => ({
    satellite_id: n,
    norad_id: n,
    canonical_name: `object ${n}`,
    sources_and_dates: "gcat: 1958 Jan 4?; satcat: 1958-01-03",
  });
  const filings = list(1435, (n) => ({
    filing_key: n,
    file_number: `SAT-${n}`,
    documents_n: 0,
    applicant_slug: n === 1 ? "ffly" : null,
  }));
  const cases = list(400, (n) => ({ case_id: n, case_type: "status_conflict", subject_ref: `norad:${n}` }));
  const real = await original<typeof import("../api/client")>();
  const { ApiError } = real;
  return {
    ...real,
    getStats: never,
    getConflictsStatus: list(34, conflict),
    getConflictsDecay: list(3554, conflict),
    getConflictsStale: list(170, conflict),
    getFilingsMethodology: never,
    getPendingFilings: async (q: string, _slug: string, limit: number, offset: number) => ({
      ...(q === "nobody" ? { total: 0, rows: [] } : await filings(limit, offset)),
      q,
    }),
    getReviewStats: never,
    getReviewCases: (_type: string, _only: string, limit: number, offset: number) => cases(limit, offset),
    getBuses: async (group: "manufacturer" | "bus", sort: string, minN: number, limit: number, offset: number, q?: string, dir?: string) => {
      asked.boards.push([group, sort, dir, minN, q, offset]);
      if (asked.wait === "boards") await never();
      const first = busBoard[group].rows[0];
      const rows = page(382, (n) => ({ ...first, slug: `cohort-${n}`, name: `cohort ${n}` }), limit, offset);
      return { ...busBoard[group], ...rows, ...asked.board };
    },
    getBus: async (slug: string, kind?: string) => {
      asked.details.push([slug, kind]);
      if (asked.wait === "details") await never();
      if (slug === "none-such") throw new ApiError("404 no such cohort for /buses/none-such", 404);
      return { ...Object.values(busDetail as Record<string, object>)[0], ...asked.detail };
    },
    getBusMethodology: never,
    getBusHistory: async (slug: string, kind?: string) => {
      asked.records.push([slug, kind]);
      return asked.wait === "history" ? never() : { snapshots: [] };
    },
    getBusProvenance: (_slug: string, _metric: string, _kind: string, limit: number, offset: number) =>
      new Promise((answer) => {
        const receipt = (n: number) => ({ ...busReceipts.rows[0], satellite_id: n, canonical_name: `object ${n}` });
        asked.receipts.push(() => answer({ ...busReceipts, ...page(40, receipt, limit, offset) }));
      }),
  };
});

let host: HTMLDivElement;
let root: Root;
let go: NavigateFunction;
let address: string;
function Shell() {
  go = useNavigate();
  const at = useLocation();
  address = at.pathname + at.search + at.hash;
  return (
    <Routes>
      <Route path="/conflicts" element={<Conflicts />} />
      <Route path="/filings" element={<Filings />} />
      <Route path="/review" element={<Review />} />
      <Route path="/buses" element={<Buses />} />
      <Route path="/buses/:slug" element={<Buses />} />
      <Route path="*" element={<p>elsewhere</p>} />
    </Routes>
  );
}
const open = async (at: string) => {
  root = createRoot(host);
  await act(async () => root.render(<MemoryRouter initialEntries={[at]}><Shell /></MemoryRouter>));
};
const navigate = (to: string | number) => act(async () => (typeof to === "number" ? go(to) : go(to)));
const press = (text: string) =>
  act(async () => [...host.querySelectorAll("button")].find((b) => b.textContent!.includes(text))!.click());
const range = () => host.querySelector(".pager .num")?.textContent;

beforeEach(() => {
  host = document.createElement("div");
  document.body.append(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

/** The window stayed under the last row, so a reader saw the end of the next page first. */
describe("a page that is turned to", () => {
  const lists = [
    ["/conflicts?tab=decay", ".table-wrap"],
    ["/filings", ".results"],
    ["/review?only=all", ".case-list"],
    ["/buses", ".table-wrap"],
  ];
  it.each(lists)("begins at its first row, unless that is in sight: %s", async (at, list) => {
    const bar = document.body.appendChild(document.createElement("div"));
    bar.className = "topbar";
    let top = 46;
    const rect = vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      return (this === bar ? { top: 0, bottom: 46 } : { top }) as DOMRect;
    });
    const jumps: Element[] = [];
    Element.prototype.scrollIntoView = function () {
      jumps.push(this);
    };
    await open(at);
    await press("Next");
    expect(jumps).toEqual([]);
    top = 45; // its first line is half under the top bar
    await press("Next");
    expect(jumps.map((e) => e.matches(list))).toEqual([true]); // the rows still are the old ones
    await press("Prev");
    expect(jumps).toHaveLength(2);
    await navigate(-1); // which leads to where the reader was (useRouteScroll)
    expect(jumps).toHaveLength(2);
    rect.mockRestore();
    bar.remove();
    delete (Element.prototype as Partial<Element>).scrollIntoView;
  });

  it("is a new list where the list scrolls by itself, and so are the hits of a search", async () => {
    await open("/filings");
    const seen = new Set([host.querySelector(".results")]);
    await press("Next");
    seen.add(host.querySelector(".results"));
    await navigate(-1);
    seen.add(host.querySelector(".results"));
    await navigate("/filings?q=starlink");
    seen.add(host.querySelector(".results"));
    expect(seen.size).toBe(4);
  });

  it("is a new list for the fleet of the next maker", async () => {
    await open("/buses/spx");
    const fleet = () => host.querySelector(".results:not(.results--whole)")!;
    fleet().scrollTop = 300;
    await navigate("/buses/plan");
    expect(fleet().scrollTop).toBe(0);
  });
});

/** Working through a list means opening one row after another, so the page has to be there again
    after Back, after a reload, and for whoever is sent the link. */
describe("a list's page", () => {
  it.each([
    ["/conflicts?tab=decay", "51–100 of 3,554"],
    ["/filings?q=starlink", "101–200 of 1,435"],
    ["/review?only=all", "51–100 of 400"],
    ["/buses?kind=bus&sort=name", "51–100 of 382"],
  ])("survives Back and a reload on %s", async (at, second) => {
    await open(at);
    await press("Next");
    expect(range()).toBe(second);
    await navigate("/resolver/45876");
    await navigate(-1);
    expect(range()).toBe(second);
    const link = address;
    await act(async () => root.unmount());
    await open(link);
    expect(range()).toBe(second);
  });

  it("goes back to the last page with rows from a page number far past the end", async () => {
    await open("/conflicts?page=90");
    expect(range()).toBe("nothing on this page · 34 total");
    await press("Prev");
    expect(range()).toBe("1–34 of 34");
  });

  it("starts over when the filter changes", async () => {
    await open("/review?only=all&page=3");
    await press("Labeled");
    expect(address).toBe("/review?only=labeled");
    expect(range()).toBe("1–50 of 400");
  });
});

/** On a phone the third tab starts past the edge, and a link that opened it showed two others. */
describe("the open conflict tab", () => {
  it("stands in the middle of a strip that is wider than the screen", async () => {
    // jsdom has no layout: every tab is 150px wide, one beside the other, on a phone of 360
    const layout = [
      vi.spyOn(HTMLElement.prototype, "offsetLeft", "get").mockImplementation(function (this: HTMLElement) {
        return [...(this.parentElement?.children ?? [])].indexOf(this) * 150;
      }),
      vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(150),
      vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(360),
    ];
    try {
      await open("/conflicts?tab=stale");
      const strip = host.querySelector(".tabs")!;
      expect(strip.scrollLeft).toBe(300 - 105);
      await press("Status");
      expect(strip.scrollLeft).toBe(-105); // a browser stops at the start of the strip
    } finally {
      layout.forEach((spy) => spy.mockRestore());
    }
  });
});

/** The link to the applicant's own satellites said "FFLY". */
it("a search of the filings that finds none says so to a screen reader too", async () => {
  await open("/filings");
  const status = host.querySelector("[role=status].sr-only")!;
  expect(status.textContent).toBe(""); // the pager has the rest
  await navigate("/filings?q=nobody");
  // it was there before: what comes with its words is not read
  expect([host.contains(status), status.textContent]).toEqual([true, host.querySelector(".state__msg")!.textContent]);
  expect(status.textContent).toMatch(/^Nothing matches “nobody”\./);
});

it("a filing says where the link beside its applicant leads", async () => {
  await open("/filings");
  const links = [...host.querySelectorAll(".filing-row a.chip")];
  expect(links.map((a) => [a.textContent, a.getAttribute("href")])).toEqual([["bus benchmarks", "/buses/ffly"]]);
});

/** The chip that names a filter goes with it, and with the keyboard on it the focus fell to the body. */
describe("a chip that clears a filter", () => {
  const clear = async () => {
    const chip = host.querySelector<HTMLButtonElement>(".searchbar .chip--clear, .review-filters .chip--clear")!;
    chip.focus();
    await act(async () => chip.click());
    expect(chip.isConnected).toBe(false);
    return document.activeElement!;
  };
  it("hands the focus to the search box beside it", async () => {
    await open("/filings?applicant_slug=ffly");
    expect((await clear()).getAttribute("aria-label")).toBe("Search pending applications");
    expect(address).toBe("/filings");
  });
  it("hands the focus to the words that take its place where there is no box", async () => {
    await open("/review?type=status_conflict");
    expect((await clear()).textContent).toBe("All kinds");
    expect(address).toBe("/review");
  });
  it("leaves the focus alone when the filter goes by another way", async () => {
    await open("/review?type=status_conflict");
    await navigate("/review");
    expect(document.activeElement).toBe(document.body);
  });
});

/** Each conflict tab goes back to the page it was left on. */
it("the conflict tabs say what they hold in words a visitor knows", async () => {
  await open("/conflicts?tab=stale");
  expect(host.querySelector(".conflict-headline")!.textContent).toBe(
    "Objects that SATCAT still lists under a company that has since been bought. The graph files them under the buyer.",
  );
  const all = CONFLICT_TABS.map((t) => [t.cardLabel, t.cardSub, t.headline].join(" ")).join(" ");
  expect(all).not.toMatch(/canonical|parsed|M&A|child|\u2014/);
});

it("a line of the decay dates breaks between two catalogs, not inside a date", async () => {
  await open("/conflicts?tab=decay");
  const cell = host.querySelector(".wrap-cell")!;
  expect(cell.textContent).toBe("gcat: 1958 Jan 4?; satcat: 1958-01-03");
  expect([...cell.children].map((c) => c.textContent)).toEqual(["gcat: 1958 Jan 4?;", "satcat: 1958-01-03"]);
});

describe("the pages of the conflict tabs", () => {
  it("are kept through a tab change, and through a visit to a satellite", async () => {
    await open("/conflicts?tab=decay");
    await press("Next");
    await press("Next");
    await press("Stale owners");
    expect(range()).toBe("1–50 of 170");
    await press("Next");
    await act(async () => host.querySelector<HTMLElement>("tr.is-link")!.click());
    expect(address).toBe("/resolver/51");
    await navigate(-1);
    expect(range()).toBe("51–100 of 170");
    await press("Decay dates");
    expect(range()).toBe("101–150 of 3,554");
    expect(address).toBe("/conflicts?tab=decay&page=3");
  });

  it("open at the first tab for an address without one, or with one that does not exist", async () => {
    await open("/conflicts?tab=nonsense");
    expect(range()).toBe("1–34 of 34");
    expect(host.querySelector(".tab.is-active")!.textContent).toBe("Status");
  });
});

describe("a row of the review queue", () => {
  it("takes the filter and the page along, so the case can lead back to them", async () => {
    await open("/review?type=status_conflict&only=all");
    await press("Next");
    await act(async () => host.querySelector<HTMLElement>(".case-row")!.click());
    expect(address).toBe("/review/51?type=status_conflict&only=all&page=2");
  });
});

/** The board and the cohort opened from it are one page, so they share an address. */
describe("the bus leaderboard", () => {
  beforeEach(() => {
    Object.assign(asked, { boards: [], details: [], records: [], wait: false, receipts: [], board: {}, detail: {} });
    window.scrollTo = () => {};
    window.matchMedia = (() => ({ matches: true })) as unknown as typeof window.matchMedia;
  });
  const lastBoard = () => asked.boards[asked.boards.length - 1];
  const pick = () => act(async () => host.querySelector<HTMLElement>("tr.is-link")!.click());
  const all = (selector: string) => [...host.querySelectorAll<HTMLElement>(selector)];
  const headings = () => all("h1").map((h) => h.textContent);
  const titles = () => all(".panel__title").map((t) => t.textContent);
  const name = Object.values(busDetail as Record<string, { benchmark: { name: string } }>)[0].benchmark.name;

  it("stays under the cohort that is opened from it, and keeps its place", async () => {
    await open("/buses");
    await press("Decayed");
    await press("Next");
    await pick();
    expect(address).toBe("/buses/cohort-51?sort=decayed_share&page=2&kind=manufacturer");
    expect(asked.details).toContainEqual(["cohort-51", "manufacturer"]);
    expect(range()).toBe("51–100 of 382");
    expect(headings()).toEqual([name]);
    expect(titles().indexOf("Leaderboard")).toBe(titles().length - 1);
    expect(titles().length).toBeGreaterThan(4);
    await act(async () => all("a").find((a) => a.textContent === "Every manufacturer")!.click());
    expect([address, range()]).toEqual(["/buses?sort=decayed_share&page=2", "51–100 of 382"]);
  });

  it("gives the name of a cohort before its numbers are there, and says what the page is about", async () => {
    const about = () => all(".vhead__desc").map((p) => p.textContent!.split(",")[0]);
    await open("/buses");
    expect(about()).toEqual(["An independent"]);
    asked.wait = "details";
    await pick();
    expect(headings()).toEqual(["cohort 1"]);
    expect(all(".view > .ahead .stat__value").map((v) => v.textContent)).toEqual(["····", "····", "····", "····"]);
    expect(about()).toEqual(["How soon these spacecraft go to work"]);
    asked.wait = "";
    await open("/buses/spx");
    expect(all(".ahead")).toEqual([]);
    expect(about()).toEqual(["How soon these spacecraft go to work"]);
  });

  it("leaves a cohort's receipts and their buttons in place while the next page is on its way", async () => {
    const come = () => act(async () => asked.receipts.shift()!());
    const next = () => all(".pager .btn").find((b) => b.textContent!.includes("Next"))!;
    await open("/buses/spx");
    await come();
    const pressed = next();
    await press("Next");
    expect(range()).toBe("16–30 of 40");
    await come();
    await press("Next");
    await come();
    expect(range()).toBe("31–40 of 40");
    // the button that was pressed: on another one a quick second press would not count
    // (lib/secondClick.ts), and the keyboard would have lost its place
    expect(next()).toBe(pressed);
    await press("Lifetime");
    expect(all(".state__title").map((t) => t.textContent)).toContain("Loading receipts…");
  });

  it("has nothing below it until the rows of a search are there: nobody knows how many it finds", async () => {
    const loading = () => all(".state__title").map((t) => t.textContent);
    asked.wait = "boards";
    await open("/buses");
    expect(loading()).toEqual(["Loading leaderboard…", "Loading methodology…"]);
    await open("/buses?q=space");
    expect(loading()).toEqual(["Loading leaderboard…"]);
    asked.wait = "";
    await open("/buses?q=space");
    expect(loading()).toEqual(["Loading methodology…"]);
  });

  it("is of the kind of the open cohort when the address names none", async () => {
    await open("/buses/spx");
    // the title that the server wrote into the page (api/bus_head.py)
    expect(document.title).toBe("SpaceX · Satellite manufacturer · Orbital Economy Terminal");
    const up = () => all("a").find((a) => a.className === "vhead__up")!;
    expect([up().textContent, up().getAttribute("href")]).toEqual(["Every manufacturer", "/buses"]);
    await navigate("/buses/a2100?kind=bus&sort=name");
    expect([up().textContent, up().getAttribute("href")]).toEqual(["Every manufacturer", "/buses?kind=manufacturer"]);
  });

  it("has an address for every row, and one for every pending application of a cohort", async () => {
    await open("/buses/spx?kind=manufacturer&page=2");
    expect(host.querySelector("tr.is-link a")!.getAttribute("href")).toBe("/buses/cohort-51?page=2&kind=manufacturer");
    expect([...host.querySelectorAll("a[href^='/filings']")].map((a) => a.getAttribute("href"))).toEqual([
      "/filings?applicant_slug=spx",
      "/filings?q=SATMOD2025061100144",
    ]);
  });

  it("says right under its heading that a cohort was not found", async () => {
    await open("/buses/none-such");
    expect(headings()).toEqual(["Bus benchmarks"]);
    expect(host.querySelector(".vhead")!.nextElementSibling!.textContent).toContain("Not found");
  });

  it("closes the open cohort with its board: the slug may name nothing on the other one", async () => {
    await open("/buses/cohort-51?kind=manufacturer&sort=decayed_share&page=2&min=25");
    await press("Bus models");
    expect(address).toBe("/buses?kind=bus&min=25");
    expect(lastBoard()).toEqual(["bus", "fleet", "desc", 25, undefined, 0]);
    expect(headings()).toEqual(["Bus benchmarks"]);
    await navigate(-1);
    expect(range()).toBe("51–100 of 382");
    expect(headings()).toEqual([name]);
  });

  it("opens any kind for a kind that there is not, as the server's title does (api/bus_head.py)", async () => {
    await open("/buses/a2100?kind=foo");
    await navigate("/buses/spx?kind=");
    expect(asked.details).toEqual([["a2100", undefined], ["spx", undefined]]);
  });

  it("opens the board of the kind the address names, and any kind for an address without one", async () => {
    await open("/buses/a2100?kind=bus");
    expect(lastBoard()?.[0]).toBe("bus");
    expect(asked.details).toEqual([["a2100", "bus"]]);
    await navigate("/buses/a2100");
    expect(asked.details[asked.details.length - 1]).toEqual(["a2100", undefined]);
    await press("Next");
    expect(asked.details[asked.details.length - 1]).toEqual(["a2100", undefined]);
  });

  it("has every part of a cohort for whoever asks: the largest fifteen stand there first", async () => {
    const panel = () => all(".panel").find((p) => p.querySelector(".panel__title")!.textContent === "Bus models")!;
    const listed = () => [panel().querySelectorAll("tbody tr").length, panel().querySelector(".panel__meta")!.textContent];
    const parts = (n: number) =>
      Array.from({ length: n }, (_, i) => ({ slug: `b-${i}`, name: `B ${i}`, fleet_total: 99 - i, fleet_on_orbit: 1 }));
    asked.detail = { constituents: parts(15) };
    await open("/buses/spx");
    expect(listed()).toEqual([15, "largest fleet first"]);
    expect(panel().textContent).not.toContain("Show");
    asked.detail = { constituents: [] };
    await navigate("/buses/nobody");
    expect(panel().querySelector(".state__title")!.textContent).toBe("No constituents attributed");
    asked.detail = { constituents: parts(86) };
    await navigate("/buses/lm");
    expect(listed()).toEqual([15, "the 15 with the largest fleets, of 86"]);
    await press("Show all 86");
    expect(listed()).toEqual([86, "largest fleet first"]);
    expect(panel().querySelector("button")!.getAttribute("aria-expanded")).toBe("true");
    // whoever looks at one of them after the other finds the list as it was
    await act(async () => panel().querySelectorAll("tbody a")[40].dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true })));
    expect([address, listed()[0]]).toEqual(["/buses/b-40?kind=bus", 15]);
    await navigate(-1);
    expect([address, listed()[0]]).toEqual(["/buses/lm?parts=all", 86]);
    window.scrollBy = () => {};
    await press("Show the first 15");
    expect([address, listed()[0]]).toEqual(["/buses/lm", 15]);
    await navigate(-1); // opening it was no step of its own
    expect(address).toBe("/buses/nobody");
  });

  it("has the monthly record of the cohort whose figures it shows, also under a slug that has merged", async () => {
    const { benchmark, kind } = Object.values(busDetail as Record<string, { benchmark: { slug: string }; kind: string }>)[0];
    asked.detail = { aliased_from: "merged" };
    await open("/buses/merged");
    expect(host.textContent).toContain("Opened as merged");
    expect(asked.records).toEqual([[benchmark.slug, kind]]);
  });

  it("says what is known of a cohort's lifetimes", async () => {
    const told = async (figures: object) => {
      const { benchmark } = Object.values(busDetail as unknown as Record<string, { benchmark: object }>)[0];
      asked.detail = { benchmark: { ...benchmark, ...figures } };
      await navigate(`/buses/c-${asked.details.length}`);
      return all(".view > .stack .stat")[3].querySelector(".stat__sub")!.textContent;
    };
    await open("/buses");
    expect(await told({ median_lifetime_years: 12.25, decayed_count: 4 })).toBe("median life 12.3 yrs");
    // half of the fleet had come down, over the words "no decayed cohort"
    expect(await told({ median_lifetime_years: null, decayed_count: 1, decayed_share_pct: 50 })).toBe("no lifetime on record");
    expect(await told({ median_lifetime_years: null, decayed_count: 0, decayed_share_pct: 0 })).toBe("none has decayed");
  });

  /** The number of a fleet opened a page of raw JSON in a new tab. */
  describe("the satellites behind a number", () => {
    const come = () => act(async () => asked.receipts.splice(0).forEach((answer) => answer()));
    const metric = () => all(".tab.is-active").map((t) => t.textContent)[0];
    const json = () => all("a").find((a) => a.textContent === "as JSON")?.getAttribute("href");
    const number = () => host.querySelector<HTMLElement>(".stat .receipt-link")!;
    const focused = () => document.activeElement!.textContent;

    it("are where the board's number leads, once nothing above them moves any more", async () => {
      await open("/buses?q=space");
      asked.wait = "history";
      await act(async () => host.querySelector<HTMLElement>("tbody .receipt-link")!.click());
      expect(address).toBe("/buses/cohort-1?q=space&kind=manufacturer#receipts");
      await come();
      expect(focused()).not.toBe("Receipts");
      asked.wait = "";
      await navigate(-1);
      await act(async () => host.querySelector<HTMLElement>("tbody .receipt-link")!.click());
      expect(focused()).not.toBe("Receipts"); // their own rows are not there yet
      await come();
      expect(focused()).toBe("Receipts");
    });

    it("are where the page's own numbers lead, whatever was open there", async () => {
      await open("/buses/spx?kind=manufacturer");
      await come();
      expect(focused()).not.toBe("Receipts"); // nobody has asked for them
      await press("Next");
      await press("Lifetime");
      await come();
      expect([metric(), json()]).toEqual(["Lifetime", "/api/buses/spx/provenance?metric=lifetime&kind=manufacturer"]);
      await act(async () => number().click());
      await come();
      expect([address, metric(), focused()]).toEqual(["/buses/spx?kind=manufacturer#receipts", "Fleet", "Receipts"]);
      expect(json()).toBe("/api/buses/spx/provenance?metric=fleet&kind=manufacturer");
      // the other numbers, and the same once more, from other places of the page
      for (const [i, of] of [[2, "Station-keeping"], [1, "Time to operational"]] as const) {
        number().focus();
        await act(async () => all(".stat .receipt-link")[i].click());
        await come();
        expect([metric(), focused()]).toEqual([of, "Receipts"]);
      }
      await press("Lifetime");
      number().focus();
      await act(async () => number().click());
      await come();
      expect([metric(), focused()]).toEqual(["Fleet", "Receipts"]);
    });

    it("are as they were for whoever comes back to them", async () => {
      await open("/buses/spx?sort=name");
      await come();
      await press("GP coverage");
      await come();
      await press("Next");
      await come();
      expect(address).toBe("/buses/spx?sort=name&receipts_of=coverage&receipts_page=2");
      await navigate("/elsewhere");
      await navigate(-1);
      await come();
      expect([metric(), range()]).toEqual(["GP coverage", "16–30 of 40"]);
      expect(focused()).not.toBe("Receipts");
      // the numbers of the board below are of the fleet, and so is what they lead to
      const numbers = all("tbody .receipt-link").map((a) => a.getAttribute("href"));
      expect(numbers[0]).toBe("/buses/cohort-1?sort=name&kind=manufacturer#receipts");
      await navigate(-1);
      await come();
      expect([metric(), range()]).toEqual(["GP coverage", "1–15 of 40"]);
      await navigate(-1);
      await come();
      expect([address, metric(), range()]).toEqual(["/buses/spx?sort=name", "Fleet", "1–15 of 40"]);
      // the figure that is open already, by its number: it begins at its first row again
      await press("Station-keeping");
      await come();
      await press("Next");
      await act(async () => all(".stat .receipt-link")[2].click());
      await come();
      expect([address, range(), focused()]).toEqual([
        "/buses/spx?sort=name&receipts_of=station_keeping#receipts", "1–15 of 40", "Receipts",
      ]);
    });

    it("are not there for a cohort that only the archive has", async () => {
      const retired = { is_retired: true, last_published_month: "2026-08-01", methodology_version: "1.6", explanation: "x" };
      asked.detail = { retired, provenance: null };
      await open("/buses/saman?kind=bus");
      expect(titles()).not.toContain("Receipts");
      expect(number()).toBeNull();
      expect(asked.receipts).toEqual([]);
    });
  });

  it("says why a search has found a maker, and what the other board has for one that finds none", async () => {
    const state = () => host.querySelector(".state")!;
    const row = { ...busBoard.manufacturer.rows[0], slug: "hec", name: "HEC", manufacturer_country: "US" };
    asked.board = { rows: [{ ...row, found_as: "Hughes Electronics Corp." }], total: 1 };
    await open("/buses?q=hughes");
    expect(host.querySelector("tbody td")!.textContent).toBe("HEC · Hughes Electronics Corp. · US");
    asked.board = { rows: [], total: 0, elsewhere: { group: "bus", total: 7 } };
    await navigate("/buses?q=A2100&min=25");
    expect(state().querySelector(".state__title")!.textContent).toBe("No manufacturer matches A2100");
    expect(state().querySelector("a")!.textContent).toBe("7 bus models do");
    asked.board = {};
    await act(async () => state().querySelector("a")!.click());
    expect(address).toBe("/buses?kind=bus&min=25&q=A2100");
    expect(lastBoard()).toEqual(["bus", "fleet", "desc", 1, "A2100", 0]);
    asked.board = { ...busBoard.bus, rows: [], total: 0, elsewhere: { group: "manufacturer", total: 1 } };
    await navigate("/buses?kind=bus&q=hughes");
    expect(state().textContent).toBe("No bus model matches hughes1 manufacturer does");
    asked.board = { rows: [], total: 0, elsewhere: { group: "bus", total: 0 } };
    await navigate("/buses?q=nowhere");
    expect(state().textContent).toBe("No manufacturer matches nowhereTry a part of the name, or clear the search.");
  });

  it("speaks of the word that it has looked for, also to a screen reader, while it looks for the next", async () => {
    const status = () => host.querySelector("[role=status].sr-only")!;
    await open("/buses");
    const first = status();
    expect(first.textContent).toBe(""); // the pager has the rest
    asked.board = { rows: [], total: 0, elsewhere: { group: "bus", total: 7 } };
    await navigate("/buses?q=zzzz");
    const said = () => [status().textContent, host.querySelector(".state")!.textContent];
    const zzzz = ["No manufacturer matches zzzz", "No manufacturer matches zzzz7 bus models do"];
    expect(said()).toEqual(zzzz);
    expect(status()).toBe(first); // what comes with its words is not read
    asked.wait = "boards";
    await navigate("/buses?q=spacex");
    expect(said()).toEqual(zzzz);
    expect(host.querySelector(".state a")!.getAttribute("href")).toBe("/buses?kind=bus&q=zzzz");
    await navigate("/buses"); // the word is taken out
    expect(said()).toEqual(zzzz);
  });

  it("starts a column in its own direction and turns it around on the second click", async () => {
    await open("/buses");
    await press("TTO days");
    expect(lastBoard()).toEqual(["manufacturer", "tto", "asc", 5, undefined, 0]);
    await press("TTO days");
    expect(address).toBe("/buses?sort=tto&dir=desc");
    await press("Fleet");
    expect(address).toBe("/buses");
  });
});

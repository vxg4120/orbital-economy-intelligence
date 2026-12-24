// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation, useNavigate, type NavigateFunction } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RouteMeta } from "../components/RouteMeta";
import { useRouteScroll } from "../hooks/useRouteScroll";
import { Operators } from "../views/Operators";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
// every step draws the whole view, which takes seconds on a busy machine
vi.setConfig({ testTimeout: 20_000 });
// jsdom lays nothing out, and a chart without a size draws nothing
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
Element.prototype.getBoundingClientRect = () => ({ top: 0, bottom: 0, width: 400, height: 148 }) as DOMRect;
Element.prototype.getClientRects = function () {
  return (this.isConnected ? [{}] : []) as unknown as DOMRectList;
};

/** what an operator's own numbers wait for */
const asked = vi.hoisted(() => ({ answer: Promise.resolve() }));

// 130 operators, the seventh of them known to a catalog as "Hughes". Each owns 120 objects, the
// first 90 active and the rest reentered.
vi.mock("../api/client", async (original) => {
  const { ApiError } = await original<typeof import("../api/client")>();
  const numbered = <T,>(n: number, row: (i: number) => T) => Array.from({ length: n }, (_, i) => row(i + 1));
  const page = <T,>(rows: T[], limit: number, offset: number) => ({
    rows: rows.slice(offset, offset + limit),
    total: rows.length,
  });
  const league = numbered(130, (n) => ({
    operator_id: n,
    canonical_name: n === 1 ? "Zhongguo Weixing Wangluo Jituan YG" : `Company ${n}`,
    country: "France",
    operator_class: n === 2 ? null : "commercial",
    parent_name: n === 3 ? "Eutelsat" : null,
    fleet_total: 13675,
    fleet_on_orbit: 11219,
    fleet_active: 10851,
  }));
  const fleet = numbered(120, (n) => ({
    satellite_id: 1000 + n,
    norad_id: 40000 + n,
    cospar_id: null,
    canonical_name: `Satellite ${n}`,
    object_type: n === 91 ? "ROCKET_BODY" : "PAYLOAD",
    launch_date: "2024-06-08",
    decay_date: n === 102 ? "2025-01-01" : n > 90 ? "2025-12-28" : null,
    decay_precision: n === 102 ? "year" : n > 90 ? "day" : null,
    canonical_status: n > 90 ? "DECAYED" : "ACTIVE",
  }));
  return {
    ...(await original<object>()),
    getCongestion: () => new Promise(() => {}),
    getOperators: async (limit: number, offset: number, _sort: string, q = "") => ({
      ...page(
        league
          .filter((r) => !q || r.canonical_name.includes(q) || (q === "Hughes" && r.operator_id === 7))
          .map((r) => ({ ...r, matched_alias: q === "Hughes" ? "Hughes Network" : null })),
        limit,
        offset,
      ),
      with_fleet: 120,
      with_on_orbit: 90,
    }),
    getOperator: async (id: number) => {
      await asked.answer;
      const row = league[id - 1];
      if (!row) throw new ApiError(`404 operator not found for /operators/${id}`, 404);
      return {
        operator: { ...row, fleet_total: 120, fleet_on_orbit: 90, fleet_active: 90 },
        parents: id === 1 ? [{ operator_id: 9, canonical_name: "Company 9" }] : [],
        children: [],
        fleet_by_status: { ACTIVE: 90, DECAYED: 30 },
        fleet_by_regime: { LEO: 90 },
        acquisitions: [],
        top_satellites: [],
      };
    },
    getOperatorSatellites: async (_id: number, status: string, limit: number, offset: number) =>
      page(fleet.filter((s) => !status || s.canonical_status === status), limit, offset),
  };
});

let host: HTMLDivElement;
let root: Root | undefined;
let go: NavigateFunction;
let address: string;
function Shell() {
  go = useNavigate();
  const at = useLocation();
  address = at.pathname + at.search;
  useRouteScroll();
  return (
    <main>
      <RouteMeta />
      <Routes>
        <Route path="/operators" element={<Operators />} />
        <Route path="/operators/:operatorId" element={<Operators />} />
        <Route path="*" element={<p>elsewhere</p>} />
      </Routes>
    </main>
  );
}
const close = () => act(async () => root?.unmount());
/** a fresh visit, in place of the last one */
const open = async (at: string) => {
  await close();
  root = createRoot(host);
  await act(async () => root!.render(<MemoryRouter initialEntries={[at]}><Shell /></MemoryRouter>));
};
const reload = () => open(address);
const back = () => act(async () => go(-1));
const click = (el: HTMLElement) => act(async () => el.click());
const all = (selector: string) => [...host.querySelectorAll<HTMLElement>(selector)];
const press = (text: string, of = 0) =>
  click(all("button").filter((b) => b.textContent!.includes(text))[of]);
const row = (name: string) => all("tr.is-link").find((r) => r.textContent!.includes(name))!;
/** where the league stands, then the fleet of the open operator above it */
const ranges = () =>
  [".view > .panel .pager .num", ".stack .pager .num"].flatMap((at) => all(at).map((r) => r.textContent));

beforeEach(() => {
  asked.answer = Promise.resolve();
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  host = document.createElement("div");
  document.body.append(host);
});
afterEach(async () => {
  await close();
  root = undefined;
  host.remove();
});

/** Audit 2026-12-22: names that never wrapped took 790 px, so the numbers the league is sorted by
    were out of sight on phones, tablets and 1,280 px laptops. */
describe("a row of the league", () => {
  it("has its numbers right after the name", async () => {
    await open("/operators");
    expect(all("th").map((h) => h.textContent!.replace(/[^\w -]/g, ""))).toEqual([
      "Operator", "Fleet", "On-orbit", "Active", "Country", "Class",
    ]);
    expect([...row("Company 5").children].map((c) => c.textContent)).toEqual([
      "Company 5", "13,675", "11,219", "10,851", "France", "commercial",
    ]);
  });

  it("says in words what the operator belongs to, and what is no operator", async () => {
    await open("/operators");
    expect(row("Company 3").firstElementChild!.textContent).toBe("Company 3part of Eutelsat");
    expect(row("Company 2").lastElementChild!.textContent).toBe("owner code");
  });

  it("leads with the English name of a transliterated one, and says whose the other name is", async () => {
    await open("/operators");
    const [english, catalog] = row("Zhongguo").querySelectorAll("td:first-child span span");
    // as on its page: bare, the "Morroco" of the catalogs under "Morocco" looked like our own slip
    expect([english.textContent, catalog.textContent]).toEqual([
      "China Satellite Network Group", "cataloged as Zhongguo Weixing Wangluo Jituan YG",
    ]);
  });
});

/** Audit 2026-12-22: the count stood in the panel's head, wrapped there when the answer came and
    pushed the table down under the reader's finger. */
describe("the count above the league", () => {
  const head = () => host.querySelector(".panel__meta")!.textContent;
  const lead = () => host.querySelector(".panel__lead")?.textContent;

  it("comes with the rows, under a head that says the same before and after", async () => {
    await open("/operators");
    expect([head(), lead()]).toEqual([
      "sorted by fleet",
      "120 of 130 operators own at least one cataloged object, and 90 of them still have one in orbit.",
    ]);
    await press("Operator");
    expect(head()).toBe("sorted by name");
  });

  it("is of what a search found, and is left to the empty state when that is nothing", async () => {
    await open("/operators?q=Company+12");
    expect([head(), lead()]).toEqual(["sorted by fleet", "11 operators match the search."]);
    await open("/operators?q=nobody");
    expect(lead()).toBeUndefined();
  });
});

describe("the league beside an open operator", () => {
  it("keeps its page and sort through a row and a reload", async () => {
    await open("/operators?page=2");
    await press("Operator");
    expect(address).toBe("/operators?sort=name");
    await press("Next");
    await click(row("Company 120"));
    expect([address, ranges()[0]]).toEqual(["/operators/120?sort=name&page=2", "101–130 of 130"]);
    await reload();
    expect(ranges()[0]).toBe("101–130 of 130");
  });

  it("is on the same page after Back", async () => {
    await open("/operators?page=2");
    await click(row("Company 120"));
    await back();
    expect([address, ranges()[0]]).toEqual(["/operators?page=2", "101–130 of 130"]);
  });

  it("keeps them on the way to a parent as well", async () => {
    await open("/operators/1?page=2");
    await click(all("a.op-chip")[0]);
    expect([address, ranges()[0]]).toEqual(["/operators/9?page=2", "101–130 of 130"]);
  });

  it("leaves the operator's name on the browser's tab as either list is paged", async () => {
    const name = "Company 5 · Satellite operator · Orbital Economy Terminal";
    await open("/operators/5");
    await press("Next", 1);
    expect([address, document.title]).toEqual(["/operators/5?page=2", name]);
    await press("Decayed");
    expect([address, document.title]).toEqual(["/operators/5?page=2&fleet_status=DECAYED", name]);
    await act(async () => go("/operators"));
    expect(document.title).toBe("Operators · Orbital Economy Terminal");
  });
});

/** The page of SpaceX opened with a heading that said "Operators" and a list of a hundred of them;
    its own numbers came 3,000 px further down on a phone. */
describe("an open operator", () => {
  const titles = () => all(".panel__title").map((t) => t.textContent);

  it("is what its page is about, and the league follows", async () => {
    await open("/operators/5");
    expect(all("h1").map((h) => h.textContent)).toEqual(["Company 5"]);
    expect(titles()).toEqual([
      "Fleet by status", "Fleet by regime", "Acquisition history", "Fleet", "Operator league", "Orbital congestion",
    ]);
  });

  it("opens at the top of its page and takes the focus to its name, a second time as well", async () => {
    await open("/operators?page=2");
    for (const el of [row("Company 120").querySelector("a")!, row("Company 120")]) {
      vi.mocked(window.scrollTo).mockClear();
      el.focus();
      expect(document.activeElement).toBe(el);
      await click(el);
      await act(() => new Promise((done) => setTimeout(done, 100)));
      expect(vi.mocked(window.scrollTo).mock.calls).toEqual([[0, 0]]);
      expect(document.activeElement).toBe(host.querySelector("h1"));
      expect(document.activeElement!.textContent).toBe("Company 120");
    }
  });

  it("leads back to the league as it was left", async () => {
    await open("/operators?sort=name&page=2");
    await click(row("Company 120"));
    await click(all("a").find((a) => a.textContent === "Every operator")!);
    expect([address, ranges()]).toEqual(["/operators?sort=name&page=2", ["101–130 of 130"]]);
  });

  it("has the name from the league before its numbers are there, and else a gap in its place", async () => {
    let answer = () => {};
    asked.answer = new Promise((done) => (answer = done));
    const heading = () => host.querySelector("h1")!;
    await open("/operators/1");
    expect(heading().textContent).toBe("China Satellite Network Group");
    expect(heading().nextElementSibling!.textContent).toBe("cataloged as Zhongguo Weixing Wangluo Jituan YG");
    expect(all(".fleet-tiles .stat").map((t) => t.textContent)).toEqual(["Fleet····", "On orbit····", "Active····"]);
    await click(row("Company 5"));
    expect(heading().textContent).toBe("Company 5");
    // the league is on another page
    await open("/operators/120");
    expect([heading().textContent, heading().hasAttribute("data-arriving")]).toEqual(["", true]);
    await act(async () => answer());
    expect([heading().textContent, heading().hasAttribute("data-arriving")]).toEqual(["Company 120", false]);
  });

  it.each([
    ["foo", "Operator not found"],
    ["1e3", "Operator not found"],
    ["9999", "Nothing in the catalog answers to that address"],
  ])("is said not to exist right under the heading of the league at /operators/%s", async (id, said) => {
    await open(`/operators/${id}`);
    expect(host.querySelector("h1")!.textContent).toBe("Operators");
    expect(host.querySelector(".vhead")!.nextElementSibling!.textContent).toContain(said);
  });
});

/** Audit 2026-12-22: the bars of an operator's page carried no number and no axis. */
describe("the charts of an operator", () => {
  it("print the count at the end of every bar, and its share of the whole", async () => {
    await open("/operators/5");
    expect(all(".minibar-wrap").map((c) => c.querySelectorAll(".minibar__val").length)).toEqual([2, 1]);
    expect(all(".minibar__val").map((t) => t.textContent)).toEqual(["90", "30", "90"]);
    expect(all(".minibar__share").map((t) => t.textContent)).toEqual(["75.0%", "25.0%", "100.0%"]);
  });

  it("draw every bar against the longest of its chart", async () => {
    await open("/operators/5");
    expect(all(".minibar__bar").map((b) => b.style.width)).toEqual(["100%", "33.33%", "100%"]);
  });
});

/** Audit 2026-12-22: 1,483 operators in pages of 100, and no way to find one. */
describe("the operator search", () => {
  const search = async (text: string) => {
    const input = host.querySelector<HTMLInputElement>('[role="search"] input')!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, text);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => input.form!.requestSubmit());
  };

  it("narrows the league, stays in the address and goes along with a row", async () => {
    await open("/operators?page=2");
    await search("Company 12");
    expect([address, ranges()[0]]).toEqual(["/operators?q=Company+12", "1–11 of 11"]);
    await click(row("Company 129"));
    expect([address, ranges()[0]]).toEqual(["/operators/129?q=Company+12", "1–11 of 11"]);
    await reload();
    expect(host.querySelector("input")!.value).toBe("Company 12");
    expect(ranges()[0]).toBe("1–11 of 11");
  });

  it("says by which other name it found one", async () => {
    await open("/operators?q=Hughes");
    expect(row("Company 7").firstElementChild!.textContent).toBe("Company 7also listed as Hughes Network");
  });

  it("says when it found nothing, also to a screen reader, and clears", async () => {
    await open("/operators");
    const status = host.querySelector("[role=status].sr-only")!;
    expect(status.textContent).toBe(""); // the pager has the rest
    await search("nobody");
    expect(host.querySelector(".state__title")!.textContent).toBe("No operator matches nobody");
    // one that was there before: what comes with its words is not read
    expect([status.isConnected, status.textContent]).toEqual([true, "No operator matches nobody"]);
    await press("clear search");
    expect([address, ranges()[0], status.textContent]).toEqual(["/operators", "1–100 of 130", ""]);
    expect(document.activeElement).toBe(host.querySelector("input"));
  });
});

/** Audit 2026-12-22: SpaceX showed 20 of its 13,675 objects, and no way to the rest. */
describe("the fleet of an operator", () => {
  const tabs = () => all(".tab").map((t) => t.textContent);
  const rows = () => all("a.result-row");

  it("is listed whole, in pages, with a link to every object", async () => {
    await open("/operators/5");
    expect([ranges()[1], rows().length]).toEqual(["1–50 of 120", 50]);
    expect(rows()[0].getAttribute("href")).toBe("/resolver/1001");
    expect(rows()[0].textContent).toBe("Satellite 1NORAD 40001 · launched 2024-06-08Active");
    // the list scrolls in its own box, and a page opens at its top
    host.querySelector(".fleet-list")!.scrollTop = 900;
    await press("Next");
    expect(host.querySelector(".fleet-list")!.scrollTop).toBe(0);
    await press("Next");
    expect([address, ranges()[1], rows().length]).toEqual(["/operators/5?fleet_page=3", "101–120 of 120", 20]);
    expect(rows()[0].textContent).toBe(
      "Satellite 101NORAD 40101 · launched 2024-06-08 · decay date 2025-12-28Decayed",
    );
    // of the next one GCAT knows the year only
    expect(rows()[1].textContent).toContain(" · decay date 2025Decayed");
  });

  it("is narrowed to a status by a tab that carries its count", async () => {
    await open("/operators/5?page=2&fleet_page=2");
    expect(tabs()).toEqual(["All120", "Active90", "Decayed30"]);
    host.querySelector(".fleet-list")!.scrollTop = 900;
    await press("Active");
    expect(host.querySelector(".fleet-list")!.scrollTop).toBe(0);
    host.querySelector(".fleet-list")!.scrollTop = 900;
    await press("Decayed");
    expect(host.querySelector(".fleet-list")!.scrollTop).toBe(0);
    expect(address).toBe("/operators/5?page=2&fleet_status=DECAYED");
    expect(ranges()).toEqual(["101–130 of 130", "1–30 of 30"]);
    expect(rows()[0].textContent).toContain("rocket body");
    expect(all(".tab.is-active").map((t) => t.getAttribute("aria-pressed"))).toEqual(["true"]);
  });

  it("is where it was left after a visit to a satellite", async () => {
    await open("/operators/5?fleet_status=ACTIVE&fleet_page=2");
    await click(rows()[0]);
    expect(address).toBe("/resolver/1051");
    await back();
    expect(ranges()[1]).toBe("51–90 of 90");
  });

  it("starts from its first page for the next operator", async () => {
    await open("/operators/5?page=2");
    host.querySelector(".fleet-list")!.scrollTop = 900;
    await click(row("Company 119"));
    expect(host.querySelector(".fleet-list")!.scrollTop).toBe(0);
    await open("/operators/5?page=2&fleet_status=ACTIVE&fleet_page=2");
    await click(row("Company 120"));
    expect([address, ranges()[1]]).toEqual(["/operators/120?page=2", "1–50 of 120"]);
  });

  it("says so when the address names a status it has none of", async () => {
    await open("/operators/5?fleet_status=SPARE");
    expect(tabs()).toEqual(["All120", "Active90", "Decayed30", "Spare0"]);
    expect(host.textContent).toContain("No object with this status");
  });
});

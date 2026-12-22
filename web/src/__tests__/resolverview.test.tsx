// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation, useNavigate, type NavigateFunction } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getSatellite, searchSatellites } from "../api/client";
import type { SatelliteDetail } from "../api/types";
import { RouteMeta } from "../components/RouteMeta";
import { Resolver } from "../views/Resolver";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

vi.mock("../api/client", async (original) => ({
  ...(await original<object>()),
  searchSatellites: vi.fn(),
  getSatellite: vi.fn(),
  getSatelliteTrack: () => new Promise(() => {}),
}));

const VOYAGER: SatelliteDetail = {
  satellite: {
    satellite_id: 10321,
    norad_id: 10321,
    cospar_id: "1977-084A",
    canonical_name: "Voyager 77-2",
    object_type: "PAYLOAD",
    launch_date: "1977-09-05",
    decay_date: null,
    operator_name: "Jet Propulsion Lab",
    canonical_status: "ACTIVE",
  },
  identifiers: [],
  ownership: [],
  status_history: [],
  assertions: [],
  conflicts: [],
  latest_elements: null,
  merge_events: [],
};

let host: HTMLDivElement;
let root: Root;
let go: NavigateFunction;
let address: string;
function Shell() {
  go = useNavigate();
  const at = useLocation();
  address = at.pathname + at.search;
  return (
    <>
      <RouteMeta />
      <Routes>
        <Route path="/resolver" element={<Resolver />} />
        <Route path="/resolver/:satelliteId" element={<Resolver />} />
        <Route path="*" element={<p>elsewhere</p>} />
      </Routes>
    </>
  );
}
const open = async (at: string) => {
  root = createRoot(host);
  await act(async () => root.render(<MemoryRouter initialEntries={[at]}><Shell /></MemoryRouter>));
};
const reload = async (at = address) => {
  await act(async () => root.unmount());
  await open(at);
};
const box = () => host.querySelector<HTMLInputElement>('input[type="search"]')!;
const type = (text: string) =>
  act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    setter.call(box(), text);
    box().dispatchEvent(new Event("input", { bubbles: true }));
  });
const enter = () =>
  act(async () => {
    box().form!.requestSubmit();
  });
const rows = () => [...host.querySelectorAll<HTMLButtonElement>(".result-row")];

beforeEach(() => {
  host = document.createElement("div");
  document.body.append(host);
  vi.mocked(searchSatellites).mockImplementation(async (q) => ({
    results: q === "voyager" ? [{ ...VOYAGER.satellite, matched_name: "VOYAGER 1" }] : [],
    truncated: false,
  }));
  vi.mocked(getSatellite).mockResolvedValue(VOYAGER);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.clearAllMocks();
});

/** Opening one hit after another is what the search is for, so it has to outlive the opening of a
    hit, a reload and a trip to another page. */
describe("the resolver's search", () => {
  it("stays in the address through a pick, a reload and Back", async () => {
    await open("/resolver");
    await type("voyager");
    await enter();
    expect(address).toBe("/resolver?q=voyager");
    await act(async () => rows()[0].click());
    expect(address).toBe("/resolver/10321?q=voyager");
    expect(rows()[0].getAttribute("aria-current")).toBe("true");
    await reload();
    expect(box().value).toBe("voyager");
    expect(rows()).toHaveLength(1);
    await act(async () => go("/conflicts"));
    await act(async () => go(-1));
    expect(box().value).toBe("voyager");
    expect(rows()).toHaveLength(1);
  });
  it("goes away with a link that does not carry it", async () => {
    await open("/resolver?q=zzz");
    await act(async () => host.querySelector<HTMLElement>('.example-list a[href="/resolver/10321"]')!.click());
    expect(address).toBe("/resolver/10321");
    expect(box().value).toBe("");
  });
  it("counts the hits, and says nothing over an empty box", async () => {
    await open("/resolver?q=voyager");
    const meta = () => host.querySelector(".panel__meta")?.textContent;
    expect(meta()).toBe("1 hit");
    await act(async () => go("/resolver"));
    expect(meta()).toBe("");
  });
});

/** On a phone the card opens under the results, out of sight. */
describe("a picked satellite", () => {
  it("takes the focus once its card is there", async () => {
    await open("/resolver?q=voyager");
    let answer = (_: SatelliteDetail) => {};
    vi.mocked(getSatellite).mockReturnValue(new Promise((done) => (answer = done)));
    await act(async () => {
      rows()[0].focus();
      rows()[0].click();
    });
    expect(document.activeElement).toBe(rows()[0]);
    await act(async () => answer(VOYAGER));
    expect(document.activeElement).toBe(host.querySelector(".idhead__name"));
  });
  it("keeps its name on the browser tab while the search changes", async () => {
    await open("/resolver/10321");
    const title = "Voyager 77-2 (NORAD 10321) · Orbital Economy Terminal";
    expect(document.title).toBe(title);
    await type("voyager");
    await enter();
    expect(address).toBe("/resolver/10321?q=voyager");
    expect(document.title).toBe(title);
  });
  it("is shown too when it cannot be had", async () => {
    await open("/resolver?q=voyager");
    vi.mocked(getSatellite).mockRejectedValue(new Error("404 satellite not found for /satellites/10321"));
    await act(async () => rows()[0].click());
    expect(document.activeElement!.textContent).toContain("Nothing in the catalog answers to that address.");
    await act(async () => go("/resolver/foo"));
    expect(document.activeElement!.textContent).toContain("No object with id “foo”.");
  });
});

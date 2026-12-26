// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes, useLocation, useNavigate, type NavigateFunction } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getReachability, getReachabilityPasses, searchSatellites, type ReachabilityOpts } from "../api/client";
import { Reachability, Transmitter } from "../views/Reachability";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

vi.mock("../api/client", async (original) => ({
  ...(await original<object>()),
  getReachability: vi.fn(),
  getReachabilityPasses: vi.fn(),
  searchSatellites: vi.fn(),
}));
const sweeps = vi.mocked(getReachability);
const schedules = vi.mocked(getReachabilityPasses);
const searches = vi.mocked(searchSatellites);

const NOW = new Date(2026, 11, 22, 14, 30, 0).getTime();
const at = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString();

/** How many satellites stand above each floor, as over a real city. */
const ABOVE: Record<number, number> = { 0: 1166, 10: 336, 20: 180, 30: 108 };
const answer = (lat: number, lon: number, { minElev = 10, limit = 60 }: ReachabilityOpts = {}) => ({
  observer: { lat, lon, alt_m: 0, min_elev: minElev },
  computed_at: new Date().toISOString(),
  candidates_screened: 13_687,
  visible_total: ABOVE[minElev],
  visible: Array.from({ length: Math.min(limit, ABOVE[minElev]) }, (_, i) => ({
    norad_id: i + 1,
    name: `satellite ${i + 1}`,
    elevation_deg: 90 - i * 0.07,
    azimuth_deg: 10,
    range_km: 600,
    element_epoch: at(-600),
    satnogs: [],
    fcc: [],
  })),
  attribution: "SatNOGS",
});
const pass = (rise: number, set: number, more = {}) => ({
  rise: at(rise),
  rise_azimuth_deg: 238,
  peak: at((rise + set) / 2),
  peak_elevation_deg: 58.1,
  peak_azimuth_deg: 304,
  set: at(set),
  set_azimuth_deg: 38,
  duration_s: (set - rise) * 60,
  in_progress: rise <= 0,
  always_up: false,
  ...more,
});
const schedule = (passes: object[]) => async (lat: number, lon: number, norad: number) =>
  ({
    norad_id: norad,
    name: `satellite ${norad}`,
    observer: { lat, lon, alt_m: 0, min_elev: 10 },
    window_hours: 24,
    element_epoch: at(-600),
    passes,
    satnogs: [],
    fcc: [],
    attribution: "SatNOGS",
  }) as never;

const hit = (norad: number, name: string, decay_date: string | null = null, decay_precision?: "year") => ({
  satellite_id: norad * 10,
  norad_id: norad,
  cospar_id: null,
  canonical_name: name,
  object_type: "payload",
  launch_date: null,
  decay_date,
  decay_precision,
  operator_name: "Zhongguo Weixing Wangluo Jituan YG",
  canonical_status: decay_date ? "decayed" : "active",
});
const CATALOG = [
  hit(25544, "ISS (ZARYA)"),
  hit(49044, "ISS (NAUKA)"),
  hit(4256, "ISS (OLD)", "1978-02-01"),
  hit(6, "SPUTNIK", "1958-01-04"),
  hit(26561, "HETE 2", "2025-01-01", "year"),
  hit(24645, "HETE 1", "2002-04-07"),
];

let host: HTMLDivElement;
let root: Root;
let go: NavigateFunction;
let address: string;
function Shell() {
  go = useNavigate();
  const here = useLocation();
  address = here.pathname + here.search;
  return (
    <Routes>
      <Route path="/reachability" element={<Reachability />} />
      <Route path="*" element={<p>elsewhere</p>} />
    </Routes>
  );
}

const wait = (ms = 0) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
const open = async (address: string) => {
  root = createRoot(host);
  await act(async () => root.render(<MemoryRouter initialEntries={[address]}><Shell /></MemoryRouter>));
  await wait();
};
const button = (text: string) =>
  [...host.querySelectorAll("button")].find((b) => b.textContent!.trim().startsWith(text));
const press = async (text: string) => {
  button(text)!.focus();
  await act(async () => button(text)!.click());
  await wait();
};
const field = (label: string) =>
  [...host.querySelectorAll("input")].find((i) => i.getAttribute("aria-label")!.startsWith(label))!;
const type = async (label: string, text: string) => {
  const input = field(label);
  input.focus();
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, text);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await wait(500); // both fields wait for a pause in the typing
};
const enter = async (label: string) => {
  await act(async () => field(label).form!.requestSubmit());
  await wait();
};
const rows = () => [...host.querySelectorAll<HTMLElement>(".reach-row")];
/** what the keyboard and a screen reader find in a row */
const opener = (row: HTMLElement) => row.querySelector("td:first-child button")!;
const count = () => host.querySelector(".pager .num")?.textContent;
const text = () => host.textContent!;

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
  sweeps.mockReset().mockImplementation(async (lat, lon, opts) => answer(lat, lon, opts) as never);
  schedules.mockReset().mockImplementation(schedule([pass(20, 26)]));
  searches.mockReset().mockImplementation(async (q) => ({
    results: CATALOG.filter((s) => (/^\d+$/.test(q) ? s.norad_id === Number(q) : s.canonical_name.includes(q))) as never,
  }));
  host = document.createElement("div");
  document.body.append(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const HOME = "/reachability?lat=34.05&lon=-118.24";

describe("the visitor's place", () => {
  it("stays out of the address until Sweep is pressed, wherever it came from", async () => {
    const position = { coords: { latitude: 34.052235, longitude: -118.243683 } };
    vi.stubGlobal("navigator", { geolocation: { getCurrentPosition: (ok: (p: object) => void) => ok(position) } });
    await open("/reachability");
    await press("Use my location");
    await wait(500);
    expect(count()).toBe("highest 60 of 336 above 10 degrees");
    expect(address).toBe("/reachability");
    await press("Sweep now");
    expect(address).toBe(HOME);
  });

  it("is rounded before anything is asked for it", async () => {
    await open("/reachability");
    await type("Latitude", "34.052235");
    await type("Longitude", "-118.243683");
    expect(sweeps.mock.calls.map(([lat, lon]) => [lat, lon])).toEqual([[34.05, -118.24]]);
    await enter("Longitude");
    expect(address).toBe(HOME);
    expect([field("Latitude").value, field("Longitude").value]).toEqual(["34.05", "-118.24"]);
  });

  it("is read from what a map copies, whichever field that is pasted into", async () => {
    const paste = async (label: string, text: string) => {
      const event = new Event("paste", { bubbles: true, cancelable: true });
      Object.assign(event, { clipboardData: { getData: () => text } });
      await act(async () => field(label).dispatchEvent(event));
      return [field("Latitude").value, field("Longitude").value, event.defaultPrevented];
    };
    await open("/reachability");
    expect(await paste("Longitude", "52.520008, 13.404954")).toEqual(["52.520008", "13.404954", true]);
    expect(await paste("Latitude", "\u221233.87")).toEqual(["-33.87", "13.404954", true]);
    expect(await paste("Longitude", "74.006\u00b0 W")).toEqual(["-33.87", "-74.006", true]);
    expect(await paste("Latitude", "10.5")).toEqual(["-33.87", "-74.006", false]); // the field's own work
    await wait(500);
    expect(sweeps.mock.lastCall!.slice(0, 2)).toEqual([-33.87, -74.01]);
  });

  it("comes back with Back", async () => {
    await open(HOME);
    await type("Latitude", "52.5");
    await type("Longitude", "13.4");
    await press("Sweep now");
    expect(address).toBe("/reachability?lat=52.5&lon=13.4");
    await act(async () => go(-1));
    await wait(500);
    expect(field("Latitude").value).toBe("34.05");
    expect(sweeps.mock.lastCall!.slice(0, 2)).toEqual([34.05, -118.24]);
  });

  it("is not swept while a field holds no place", async () => {
    await open("/reachability?lat=95&lon=5");
    expect(text()).toContain("latitude -90 to 90");
    expect(sweeps).not.toHaveBeenCalled();
  });
});

describe("the sweep", () => {
  it("says how many of how many it lists, and each floor changes that", async () => {
    await open(HOME);
    expect(count()).toBe("highest 60 of 336 above 10 degrees");
    await press("30°");
    expect(count()).toBe("highest 60 of 108 above 30 degrees");
    expect(address).toBe(`${HOME}&min=30`);
    await press("0°");
    expect(count()).toBe("highest 60 of 1,166 above the horizon");
  });

  it("goes back to the floor before with Back, as the choices on the other pages do", async () => {
    await open(HOME);
    await press("30°");
    await act(async () => go(-1));
    await wait();
    expect(address).toBe(HOME);
    expect(count()).toBe("highest 60 of 336 above 10 degrees");
  });

  it("offers more in steps, and the keyboard goes on at the first new row", async () => {
    await open(HOME);
    await press("Show the highest 200");
    expect(rows()).toHaveLength(200);
    expect(document.activeElement).toBe(opener(rows()[60]));
    await press("Show all 336");
    expect(rows()).toHaveLength(336);
    expect(document.activeElement).toBe(opener(rows()[200]));
    expect(count()).toBe("all 336 above 10 degrees");
    expect(button("Show")).toBeUndefined();
  });

  it("tells a screen reader the count once, not every minute", async () => {
    await open(HOME);
    const status = host.querySelector(".sr-only[role=status]")!;
    expect(status.textContent).toBe("highest 60 of 336 above 10 degrees");
    sweeps.mockImplementation(async (lat, lon, opts) => ({ ...answer(lat, lon, opts), visible_total: 335 }) as never);
    await wait(61_000);
    expect(count()).toBe("highest 60 of 335 above 10 degrees");
    expect(status.textContent).toBe("highest 60 of 336 above 10 degrees");
  });

  it("counts the seconds to the next one, which are no work for a browser that translates the page", async () => {
    await open(HOME);
    const said = () => {
      const page = host.cloneNode(true) as HTMLElement;
      const seconds = [...page.querySelectorAll("[translate=no]")].map((el) => (el.remove(), el.textContent));
      return [seconds, page.textContent];
    };
    const [seconds, rest] = said();
    expect(rest).toContain("next in ");
    await wait(3_000);
    expect(said()).toEqual([[`${parseInt(seconds![0]!) - 3}s`], rest]);
  });

  it("reads an older API, which sends no total", async () => {
    sweeps.mockImplementation(async (lat, lon, opts) => ({ ...answer(lat, lon, opts), visible_total: undefined }) as never);
    await open(HOME);
    expect(count()).toBe("highest 60 above 10 degrees");
    expect(button("Show")).toBeUndefined();
  });
});

describe("one satellite", () => {
  it("is found by name, up or not, and the link then holds it and the place", async () => {
    await open(HOME);
    await type("Choose a satellite", "ISS");
    expect(text()).toContain("2 satellites to choose from. 1 more match has a decay date and is not offered.");
    // by the name that the owner has on every other page
    expect(text()).toContain("ISS (ZARYA)25544 · China Satellite Network Group");
    expect(button("ISS (OLD)")).toBeUndefined();
    await press("ISS (NAUKA)");
    expect(address).toBe(`${HOME}&norad=49044`);
    expect(schedules.mock.calls).toEqual([[34.05, -118.24, 49044, { hours: 24, minElev: 10 }]]);
    expect(text()).toContain("Next pass: it rises at 14:50:00 in the WSW");
    // the search it came from is gone, and the reader goes on at its name
    expect(field("Choose a satellite").value).toBe("");
    expect(document.activeElement!.textContent).toBe("ISS (NAUKA)");
  });

  it("that came down is said to have, also when nothing else matches", async () => {
    await open(HOME);
    await type("Choose a satellite", "HETE");
    expect(text()).toContain("All 2 matches have a decay date in the catalogs, so this page has no passes for them.");
    // no more exactly than a catalog says when, here and once it is chosen
    const year = "HETE 2 has a decay date in the catalogs (2025), so this page has no passes for it.";
    await type("Choose a satellite", "HETE 2");
    expect(text()).toContain(year);
    await type("Choose a satellite", "26561");
    await enter("Choose a satellite");
    expect([address, host.querySelector(".reach-chosen .reach-line")?.textContent]).toEqual([`${HOME}&norad=26561`, year]);
  });

  /** The first twenty matches of "Progress" and of "Soyuz" came down long ago, and the page said "All
      20 matches count as decayed" while others were docked to the ISS (review of 2026-12-23). */
  it("in orbit comes before those that came down, and the page knows which are missing", async () => {
    const many = (n: number, down: boolean) =>
      Array.from({ length: n }, (_, i) => hit(1000 + i, `PROGRESS ${i}`, down ? "1985-06-01" : null));
    const says = async (q: string, results: ReturnType<typeof hit>[], truncated = true) => {
      searches.mockResolvedValue({ results, truncated });
      await type("Choose a satellite", q);
      expect(searches).toHaveBeenLastCalledWith(q, true);
      return host.querySelector(".hint[role=status]")!.textContent;
    };
    await open(HOME);
    expect(await says("Progress", [hit(68837, "PROGRESS 464"), hit(100712, "PROGRESS 465"), ...many(18, true)])).toBe(
      "2 satellites to choose from. The other matches have a decay date and are not offered.",
    );
    expect(await says("Prog", many(20, true))).toBe(
      "All matches have a decay date in the catalogs, so this page has no passes for them.",
    );
    expect(await says("Pro", many(20, false))).toBe(
      "20 satellites to choose from. There are more: add to the name, or type the NORAD number.",
    );
    const nameless = { ...hit(1, "PROGRESS X"), norad_id: null as unknown as number };
    expect(await says("Progress", [hit(68837, "PROGRESS 464"), nameless, ...many(18, true)])).toBe(
      "1 satellite to choose from. The other matches have a decay date or no NORAD number and are not offered.",
    );
    expect(await says("Progress X", [nameless, ...many(2, true)], false)).toBe(
      "2 matches have a decay date and 1 no NORAD number, so this page has no passes for them.",
    );
    expect(await says("Progress X1", [nameless, ...many(1, true)], false)).toBe(
      "1 match has a decay date and 1 no NORAD number, so this page has no passes for them.",
    );
  });

  /** Twenty others whose names begin with "Starlink-53" took its place, and the page did not say that
      it had come down (review of 2026-12-23). */
  it("that came down is named when its full name was typed, and others go by a longer one", async () => {
    const longer = (n: number) => Array.from({ length: n }, (_, i) => hit(500 + i, `STARLINK-53${10 + i}`));
    const says = async (q: string, results: ReturnType<typeof hit>[], truncated = false) => {
      searches.mockResolvedValue({ results, truncated });
      await type("Choose a satellite", q);
      return host.querySelector(".hint[role=status]")!.textContent;
    };
    await open(HOME);
    const gone = hit(44765, "STARLINK-53", "2026-11-03");
    const first = "STARLINK-53 has a decay date in the catalogs (November 3, 2026), so this page has no passes for it.";
    expect(await says("Starlink-53", [gone, ...longer(19)], true)).toBe(
      `${first} 19 other satellites to choose from. There are more: add to the name, or type the NORAD number.`,
    );
    const old = hit(1, "OLD STARLINK-53", "2020-01-01");
    expect(await says("Starlink 53", [gone, ...longer(2), old])).toBe(
      `${first} 2 other satellites to choose from. 1 more match has a decay date and is not offered.`,
    );
    // rocket stages have a name by the dozen, of which only the first comes before what flies
    const namesakes = Array.from({ length: 17 }, (_, i) => hit(900 + i, "STARLINK-53", "2026-11-03"));
    expect(await says("STARLINK 53", [gone, ...longer(2), ...namesakes], true)).toBe(
      `${first} 2 other satellites to choose from. The other matches have a decay date and are not offered.`,
    );
    // Enter takes the only match, but not when the one that was typed is another
    expect(await says("starlink-53", [gone, ...longer(1)])).toBe(`${first} 1 other satellite to choose from.`);
    await enter("Choose a satellite");
    expect(address).toBe(HOME);
    // by the name that was typed: FY-1 03 xing is FENGYUN 1C in SATCAT
    const known = { ...hit(25730, "FY-1 03 xing", "2007-01-11"), matched_name: "FENGYUN 1C" };
    expect(await says("Fengyun 1C", [known, hit(2, "FY-1 04 xing")])).toContain("FENGYUN 1C has a decay date");
    expect(await says("Fengyun-1C", [known])).toContain("FENGYUN 1C has a decay date");
    // one in orbit has that very name as well, and is what they look for as likely as not
    expect(await says("ISS", [hit(8709, "ISS"), hit(7752, "ISS", "1992-02-11"), hit(25544, "ISS (ZARYA)")])).toBe(
      "2 satellites to choose from. 1 more match has a decay date and is not offered.",
    );
  });

  it("is chosen by its number at once", async () => {
    await open(HOME);
    await type("Choose a satellite", "25544");
    await enter("Choose a satellite");
    expect(address).toBe(`${HOME}&norad=25544`);
    expect(host.querySelector("h3")!.textContent).toBe("ISS (ZARYA)");
    expect(host.querySelector<HTMLAnchorElement>('a[href="/resolver/255440"]')).not.toBeNull();
    await press("Clear");
    expect(address).toBe(HOME);
    expect(document.activeElement).toBe(field("Choose a satellite"));
  });

  it("waits for a place when the link has none, and says what will be shown", async () => {
    await open("/reachability?norad=25544");
    expect(text()).toContain("Set a place, and this page lists the passes of ISS (ZARYA) over it in the next 24 hours.");
    expect(schedules).not.toHaveBeenCalled();
    await type("Latitude", "34.05");
    await type("Longitude", "-118.24");
    expect(text()).not.toContain("Set a place");
    expect(schedules).toHaveBeenCalledTimes(1);
    expect(address).toBe("/reachability?norad=25544");
  });

  it("chosen before there is a place leads to the place", async () => {
    await open("/reachability");
    await press("ISS (ZARYA)");
    expect(address).toBe("/reachability?norad=25544");
    expect(document.activeElement).toBe(button("Use my location"));
  });

  it("that is up now says since when, and is looked at again when it sets", async () => {
    schedules.mockImplementation(schedule([pass(-3, 4), pass(90, 96)]));
    await open(`${HOME}&norad=25544`);
    expect(text()).toContain("Up now: it rose at 14:27:00 in the WSW and sets at 14:34:00 in the NE.");
    expect(host.querySelectorAll(".reach-chosen tbody tr")[0].textContent).toContain("up now");
    schedules.mockImplementation(schedule([pass(90, 96)]));
    await wait(4 * 60_000 + 2000);
    expect(schedules).toHaveBeenCalledTimes(2);
    expect(text()).toContain("Next pass: it rises at 16:00:00");
  });

  it("that never sets has no table of rises", async () => {
    schedules.mockImplementation(schedule([pass(0, 1440, { always_up: true })]));
    await open(`${HOME}&norad=25544`);
    expect(text()).toContain("from here it neither rises nor sets");
    expect(host.querySelector(".reach-chosen table")).toBeNull();
  });

  it("that came down says when, and is not asked for", async () => {
    await open("/reachability?norad=6");
    expect(text()).toContain("SPUTNIK has a decay date in the catalogs (January 4, 1958), so this page has no passes for it.");
    expect(text()).not.toContain("Set a place");
    await type("Latitude", "34.05");
    await type("Longitude", "-118.24");
    // nor when it is picked after one that does fly
    await press("ISS (ZARYA)");
    schedules.mockClear();
    await type("Choose a satellite", "6");
    await enter("Choose a satellite");
    expect(text()).toContain("SPUTNIK has a decay date in the catalogs (January 4, 1958)");
    expect(schedules).not.toHaveBeenCalled();
  });

  it("explains the API's own refusal", async () => {
    searches.mockRejectedValue(new Error("503 Service Unavailable for /satellites/search"));
    schedules.mockRejectedValue(
      new Error("404 STARLINK-1007 has a decay date in the catalogs (2026-12-12) for /reachability/passes?lat=34.05"),
    );
    await open(`${HOME}&norad=44713`);
    expect(text()).toContain("STARLINK-1007 has a decay date in the catalogs (December 12, 2026), so this page has no passes for it.");
  });

  it("that nobody catalogued is said to be unknown", async () => {
    await open("/reachability?norad=999999");
    expect(text()).toContain("No satellite in the catalog has this NORAD number.");
  });
});

describe("a long list of transmitters", () => {
  it("is cut, because the sweep comes after it, and opens on request", async () => {
    const satnogs = Array.from({ length: 41 }, (_, i) => ({ description: `Mode ${i}`, downlink_low: 145_800_000 }));
    schedules.mockImplementation(
      async (lat, lon, norad) => ({ ...((await schedule([])(lat, lon, norad)) as object), satnogs }) as never,
    );
    await open(`${HOME}&norad=25544`);
    expect(host.querySelectorAll(".reach-chosen .tx")).toHaveLength(6);
    await press("Show all 41 transmitters");
    expect(host.querySelectorAll(".reach-chosen .tx")).toHaveLength(41);
    expect(document.activeElement).toBe(button("Show the first 6"));
    expect(button("Show the first 6")!.getAttribute("aria-expanded")).toBe("true");
  });
});

/** 36 of the 41 transmitters of the space station read "down 121.100 MHz to 121.100 MHz". */
describe("the downlink of a transmitter", () => {
  const line = (downlink_low: number, downlink_high: number | null) => {
    const t = { description: "Mode V", downlink_low, downlink_high, uplink_low: null, citation: "" };
    const html = renderToStaticMarkup(<Transmitter t={t as unknown as Parameters<typeof Transmitter>[0]["t"]} />);
    return /tx__freq num">([^<]*)</.exec(html)![1];
  };
  it.each([
    [121_100_000, 121_100_000, "down 121.100 MHz"],
    [145_800_000, null, "down 145.800 MHz"],
    [437_800_000, 437_800_400, "down 437.800 MHz"], // narrower than the decimals shown
    [2_200_000_000, 2_290_000_000, "down 2200.000 MHz to 2290.000 MHz"],
  ])("from %d to %s Hz is a range only when its ends read differently", (low, high, expected) => {
    expect(line(low, high)).toBe(expected);
  });
});

describe("the panel of the observer", () => {
  it("labels the choice of degrees, and says the chosen one once", async () => {
    await open(HOME);
    const observer = host.querySelector(".reach-floor")!.closest(".panel")!;
    expect(observer.querySelector(".reach-floor .label")!.textContent).toBe("Above");
    expect(observer.querySelector(".panel__meta")!.textContent).toBe("34.05, -118.24");
    expect(button("With radio data")).toBeTruthy();
  });
});

describe("a row of the sweep", () => {
  it.each([
    ["anywhere on it", (row: HTMLElement) => row],
    ["by its button, which says whether it is open", opener],
  ])("opens the schedule under it, %s", async (_, pressed) => {
    schedules.mockImplementation(schedule([pass(-3, 4)]));
    await open(HOME);
    const row = rows()[4];
    // an ordinary row of a table has no such state, and says nothing of being pressed
    expect([row.getAttribute("aria-expanded"), row.getAttribute("tabindex")]).toEqual([null, null]);
    expect([opener(row).textContent, opener(row).getAttribute("aria-expanded")]).toEqual(["satellite 5 · 5", "false"]);
    await act(async () => (pressed(row) as HTMLElement).click());
    await wait();
    expect(opener(rows()[4]).getAttribute("aria-expanded")).toBe("true");
    expect(schedules).toHaveBeenCalledWith(34.05, -118.24, 5, { hours: 24, minElev: 10 });
    expect(host.querySelector(".reach-expand")!.textContent).toContain("Up now: it rose at 14:27:00");
    await act(async () => (pressed(row) as HTMLElement).click());
    expect(host.querySelector(".reach-expand")).toBeNull();
  });
});

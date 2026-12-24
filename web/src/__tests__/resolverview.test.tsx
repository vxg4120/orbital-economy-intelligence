// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation, useNavigate, type NavigateFunction } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getSatellite, searchSatellites } from "../api/client";
import type { SatelliteDetail, SatelliteSummary } from "../api/types";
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
const ELEMENTS: SatelliteDetail["latest_elements"] = {
  epoch: "2026-12-21T16:42:01Z",
  semi_major_axis_km: 6700,
  apogee_km: 330,
  perigee_km: 310,
  inclination: 53,
  eccentricity: 0.001,
  mean_motion: 15.8,
};
const detail = (over: Partial<SatelliteDetail>, sat: Partial<SatelliteDetail["satellite"]> = {}) => ({
  ...VOYAGER,
  ...over,
  satellite: { ...VOYAGER.satellite, ...sat },
});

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
const rows = () => [...host.querySelectorAll<HTMLAnchorElement>("a.result-row")];
const card = () => host.querySelector(".idhead")?.textContent ?? "";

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
    expect(rows()[0].getAttribute("href")).toBe("/resolver/10321?q=voyager"); // for a new tab
    expect(rows()[0].querySelector(".num")!.textContent).toBe("10321");
    const marked = () => [rows()[0].getAttribute("aria-current"), rows()[0].classList.contains("is-active")];
    expect(marked()).toEqual([null, false]);
    await act(async () => rows()[0].click());
    expect(address).toBe("/resolver/10321?q=voyager");
    expect(marked()).toEqual(["true", true]);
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
    // also to a screen reader, whose user hears nothing of the list below
    const meta = () => host.querySelector(".panel__meta [role='status']")!.textContent;
    expect(meta()).toBe("1 hit");
    vi.mocked(searchSatellites).mockReturnValue(new Promise(() => {}));
    await act(async () => go("/resolver?q=voyager+2"));
    expect(meta()).toBe("1 hit");
    await act(async () => go("/resolver"));
    expect(meta()).toBe("");
  });
  it("keeps the hits until the next ones are there", async () => {
    await open("/resolver?q=voyager");
    const list = host.querySelector<HTMLElement>(".results")!;
    let answer = (_: { results: SatelliteSummary[] }) => {};
    vi.mocked(searchSatellites).mockReturnValue(new Promise((done) => (answer = done)));
    await type("voyager 7");
    await enter();
    expect(address).toBe("/resolver?q=voyager+7");
    expect(host.querySelector(".results")).toBe(list);
    expect(list.closest("[aria-busy]")).not.toBeNull();
    expect(host.querySelector(".skeleton")).toBeNull();
    await act(async () => answer({ results: [VOYAGER.satellite, { ...VOYAGER.satellite, satellite_id: 7 }] }));
    expect(rows()).toHaveLength(2);
    expect(host.querySelector("[aria-busy]")).toBeNull();
    // the reader may have been at the end of the other list
    expect(host.querySelector(".results")).not.toBe(list);
  });
  it("leaves out the word on the empty column where there is none", async () => {
    await open("/resolver");
    const idle = () => host.querySelector(".resolver-detail--idle")?.textContent;
    expect(idle()).toContain("Select an object");
    await act(async () => go("/resolver/10321?q=voyager"));
    expect(idle()).toBeUndefined();
  });
});

/** On a phone the card opens under the results, out of sight. */
describe("a record that was merged into another", () => {
  it("shows that one, and the address follows with the search beside it", async () => {
    vi.mocked(getSatellite).mockImplementation(async (id) => detail({}, { satellite_id: id === 700 ? 512 : id }));
    await open("/resolver/700?q=voyager");
    expect(address).toBe("/resolver/512?q=voyager");
    expect(vi.mocked(getSatellite).mock.calls).toEqual([[700], [512]]);
    expect(card()).toContain("Voyager 77-2");
  });
  it("is no step of its own on the way back", async () => {
    vi.mocked(getSatellite).mockImplementation(async (id) => detail({}, { satellite_id: id === 700 ? 512 : id }));
    await open("/conflicts");
    await act(async () => go("/resolver/700"));
    expect(address).toBe("/resolver/512");
    await act(async () => go(-1));
    expect(address).toBe("/conflicts");
  });
  it("is not taken for the one before while it is on its way", async () => {
    vi.mocked(getSatellite).mockImplementation(async (id) => detail({}, { satellite_id: id }));
    await open("/resolver/512");
    let answer = (_: SatelliteDetail) => {};
    vi.mocked(getSatellite).mockReturnValue(new Promise((done) => (answer = done)));
    await act(async () => go("/resolver/600"));
    expect(address).toBe("/resolver/600");
    await act(async () => answer(detail({}, { satellite_id: 600 })));
    expect(address).toBe("/resolver/600");
  });
});

/** The page of a satellite opened with a heading that said "Resolver", and on a phone with a list of
    examples above the card. */
describe("an open satellite", () => {
  const headings = () => [...host.querySelectorAll("h1")].map((h) => h.textContent);
  const panels = () => [...host.querySelectorAll(".panel__title")].map((t) => t.textContent);

  it("is what its page is about, with the results beside it only while something is searched", async () => {
    await open("/resolver/10321");
    expect(headings()).toEqual(["Voyager 77-2"]);
    expect(panels()).not.toContain("Results");
    expect(host.querySelector(".resolver-grid, .example-list")).toBeNull();
    await type("voyager");
    await enter();
    expect(headings()).toEqual(["Voyager 77-2"]);
    expect(panels()[0]).toBe("Results");
    expect(rows()[0].getAttribute("aria-current")).toBe("true");
    await type("");
    await enter();
    expect([address, panels().includes("Results")]).toEqual(["/resolver/10321", false]);
  });
  // the search and the hits move up without it, and the second press of a double click opened another
  // satellite than the first
  it("leaves the head of the search where it is while hits are picked and searches typed", async () => {
    const head = () => host.querySelector(".vhead .vhead__title")?.outerHTML.replace(/ class="[^"]*"/, "");
    const onPaper = () => host.querySelector(".vhead:not(.vhead--aside)") !== null;
    vi.mocked(getSatellite).mockImplementation(async (id) => detail({}, { satellite_id: id }));
    await open("/resolver?q=voyager");
    expect([head(), onPaper()]).toEqual(["<h1>Resolver</h1>", true]);
    await act(async () => rows()[0].click());
    expect([head(), headings(), onPaper()]).toEqual(["<p>Resolver</p>", ["Voyager 77-2"], false]);
    await type("");
    await enter();
    expect([address, head()]).toEqual(["/resolver/10321", "<p>Resolver</p>"]);
    // another one, from a link on the card
    await act(async () => go("/resolver/25544"));
    expect([address, head(), headings()]).toEqual(["/resolver/25544", undefined, ["Voyager 77-2"]]);
    await type("voyager");
    await enter();
    await act(async () => rows()[0].click());
    expect([address, head()]).toEqual(["/resolver/10321?q=voyager", undefined]);
    await act(async () => go("/resolver?q=voyager"));
    expect(head()).toBe("<h1>Resolver</h1>");
  });
  it("has its name from the results before its card is there, and else a gap in its place", async () => {
    vi.mocked(getSatellite).mockReturnValue(new Promise(() => {}));
    await open("/resolver?q=voyager");
    await act(async () => rows()[0].click());
    expect(headings()).toEqual(["Voyager 77-2"]);
    await reload("/resolver/10321");
    expect(headings()).toEqual([""]);
    expect(host.querySelector("h1")!.hasAttribute("data-arriving")).toBe(true);
    expect(card()).toBe("····NORAD····COSPAR····Operator····Launch····Decay····");
  });
  it("is said not to exist where its card would be, and nothing moves", async () => {
    let answer = (_: Error) => {};
    vi.mocked(getSatellite).mockReturnValue(new Promise((_, no) => (answer = no)));
    await open("/resolver/99999999");
    // what stands on the page, from the top
    const parts = () => [...host.querySelector(".view")!.children].map((e) => e.className || e.tagName);
    expect(parts()).toEqual(["searchbar", "DIV"]);
    await act(async () => answer(new Error("404 satellite not found for /satellites/99999999")));
    expect(parts()).toEqual(["sr-only", "searchbar", "DIV"]); // the first one takes no room
    const said = () => [headings(), host.querySelector(".resolver-detail .state")!.textContent, panels()];
    expect(said()).toEqual([["Resolver"], "Not foundNo object with id “99999999”.Search for it", []]);
    for (const no of ["foo", "1e3", "voyager 1"]) {
      vi.mocked(getSatellite).mockClear();
      await reload(`/resolver/${encodeURIComponent(no)}`);
      expect(said()).toEqual([["Resolver"], `Not foundNo object with id “${no}”.Search for it`, []]);
      expect(getSatellite).not.toHaveBeenCalled();
    }
    // what somebody took for its number here is mostly its number in a catalog
    await act(async () => host.querySelector<HTMLElement>(".resolver-detail .state a")!.click());
    expect(address).toBe("/resolver?q=voyager%201");
    expect(headings()).toEqual(["Resolver"]);
    expect(host.querySelector(".vhead")).not.toBeNull();
  });
  it("is said not to exist beside the hits it was picked from, under the head that is there", async () => {
    await open("/resolver?q=voyager");
    vi.mocked(getSatellite).mockRejectedValue(new Error("404 satellite not found for /satellites/10321"));
    await act(async () => rows()[0].click());
    expect(headings()).toEqual(["Resolver"]);
    expect(host.querySelector(".vhead:not(.vhead--aside) h1")!.textContent).toBe("Resolver");
    expect(host.querySelector(".resolver-detail .state")!.textContent).toBe("Not foundNo object with id “10321”.");
    expect(rows()).toHaveLength(1);
  });
  it("can be asked for again when the API did not answer", async () => {
    vi.mocked(getSatellite).mockRejectedValueOnce(new Error("Failed to fetch"));
    await open("/resolver/10321");
    expect(headings()).toEqual(["Resolver"]);
    expect(host.querySelector(".resolver-detail h2")!.textContent).toBe("Signal lost");
    await act(async () => host.querySelector<HTMLElement>(".resolver-detail button")!.click());
    expect(headings()).toEqual(["Voyager 77-2"]);
  });
});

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
    expect(document.activeElement!.textContent).toContain("No object with id “10321”.");
    await act(async () => go("/resolver/foo"));
    expect(document.activeElement!.textContent).toContain("No object with id “foo”.");
  });
});

describe("the identity card", () => {
  it("gives the other names of the satellite under its heading", async () => {
    vi.mocked(getSatellite).mockResolvedValue(detail({ other_names: ["VOYAGER 1"] }));
    await open("/resolver/10321");
    expect(host.querySelector(".idhead__name")!.nextElementSibling!.textContent).toBe("Also cataloged as VOYAGER 1");
    vi.mocked(getSatellite).mockResolvedValue(detail({ other_names: ["INTELSAT 1-F1 (EARLY BIRD)", "Early Bird"] }));
    await reload("/resolver/1317");
    expect(card()).toContain("Also cataloged as INTELSAT 1-F1 (EARLY BIRD) and Early Bird");
  });

  it("names the owner and the partners of today, each with a link to its page", async () => {
    const seg = (operator_id: number, operator_name: string, role: string, valid_to: string | null = null) => ({
      operator_id, operator_name, role, valid_from: "2021-12-25", valid_to, source: "resolve", confidence: 1,
    });
    const owner = seg(7, "NASA Goddard Space Flight Center", "owner");
    const operator = () => [...host.querySelectorAll(".kv__item")].find((i) => i.textContent!.startsWith("Operator"))!;
    const links = () => [...operator().querySelectorAll("a")].map((a) => a.getAttribute("href"));
    const with_ = async (...others: ReturnType<typeof seg>[]) => {
      vi.mocked(getSatellite).mockResolvedValue(
        detail({ ownership: [owner, ...others] }, { operator_name: owner.operator_name }),
      );
      await reload("/resolver/50463");
    };
    await open("/resolver/10321");
    expect(operator().textContent).toBe("OperatorJet Propulsion Laboratory (JPL)");

    await with_(seg(8, "European Space Agency", "partner"));
    expect(operator().textContent).toBe("OperatorNASA Goddard Space Flight Centerwith European Space Agency");
    expect(links()).toEqual(["/operators/7", "/operators/8"]);
    await with_(seg(8, "European Space Agency", "partner"), seg(9, "Zhongguo Weixing Wangluo Jituan YG", "partner"));
    expect(operator().textContent).toContain("with European Space Agency and China Satellite Network Group");
    // the partners hold it at the same time, so each has a line of its own
    const lines = [...host.querySelectorAll(".tl-row")].map((r) => r.textContent);
    expect(lines.map((l) => l!.slice(0, 20))).toEqual(["ownerNASA Goddard Sp", "partnerEuropean Spac", "partnerChina Satelli"]);

    await with_(seg(8, "Former Partner", "partner", "2024-07-01"));
    expect(operator().textContent).toBe("OperatorNASA Goddard Space Flight Center");
  });

  it("says when it is expected to come down, until that day has passed", async () => {
    const inDays = (n: number) => new Date(Date.now() + n * 86_400_000).toISOString();
    const with_ = (n: number) =>
      detail({ reentry_prediction: { predicted_date: inDays(n).slice(0, 10), msg_epoch: inDays(-6) } });
    vi.mocked(getSatellite).mockResolvedValue(with_(9));
    await open("/resolver/10321");
    expect(card()).toContain("Space-Track predicts reentry on");
    vi.mocked(getSatellite).mockResolvedValue(with_(-2));
    await reload();
    expect(card()).not.toContain("predicts reentry");
  });

  it("leads to the passes of a satellite whose orbit is known", async () => {
    const link = () => host.querySelector('.idhead a[href^="/reachability"]');
    vi.mocked(getSatellite).mockResolvedValue(detail({ latest_elements: ELEMENTS }, { satellite_id: 50463, norad_id: 50465 }));
    await open("/resolver/50463");
    expect(link()?.getAttribute("href")).toBe("/reachability?norad=50465");
    expect(link()?.textContent).toBe("See when it passes over you");
    // Voyager 1 passes over nobody, what has come down passes no more, and an object without a
    // NORAD number cannot be asked about
    const without = [
      detail({}),
      detail({ latest_elements: ELEMENTS }, { canonical_status: "DECAYED" }),
      detail({ latest_elements: ELEMENTS }, { decay_date: "2026-12-20" }),
      detail({ latest_elements: ELEMENTS }, { norad_id: null }),
    ];
    for (const d of without) {
      vi.mocked(getSatellite).mockResolvedValue(d);
      await reload();
      expect(link()).toBeNull();
    }
  });

  it("prints a decay date no more exactly than it is known", async () => {
    vi.mocked(getSatellite).mockResolvedValue(
      detail({}, { canonical_status: "DECAYED", decay_date: "2023-01-01", decay_precision: "year" }),
    );
    await open("/resolver/40652");
    expect(card()).toContain("Decay2023");
    expect(card()).not.toContain("2023-01-01");
  });

  it("gives what is gone no owner after its decay date", async () => {
    const timeline = () =>
      [...host.querySelectorAll(".panel")].find((p) => p.textContent!.startsWith("Ownership timeline"))!.textContent;
    vi.mocked(getSatellite).mockResolvedValue(detail({}));
    await open("/resolver/10321");
    expect(timeline()).toContain("the owner on record, and since when");
    vi.mocked(getSatellite).mockResolvedValue(
      detail({}, { canonical_status: "DECAYED", decay_date: "2007-01-11", decay_precision: "day" }),
    );
    await reload();
    expect(timeline()).toContain("the owner on record, up to its decay date");
  });

  it("has one line for a status that stayed the same", async () => {
    vi.mocked(getSatellite).mockResolvedValue(
      detail({
        status_history: ["2026-12-21", "2026-12-20", "2026-07-08"].map((day) => ({
          canonical_status: "ACTIVE",
          observed_at: `${day}T19:10:11Z`,
          source: "satcat",
        })),
      }),
    );
    await open("/resolver/10321");
    const panel = [...host.querySelectorAll(".panel")].find((p) => p.textContent!.startsWith("Status history"))!;
    expect(panel.querySelectorAll(".assert-line")).toHaveLength(1);
    expect(panel.textContent).toContain("observed 2026-07-08 to 2026-12-21");
  });

  it("says where a craft is that is not around Earth, and why it has no element set", async () => {
    const orbit = () =>
      [...host.querySelectorAll(".panel")].find((p) => p.textContent!.startsWith("Latest orbit"))!.textContent;
    vi.mocked(getSatellite).mockResolvedValue(detail({}, { place: "is at Earth's L2 point" }));
    await open("/resolver/13181526");
    expect(card()).toContain("According to SATCAT, it is at Earth's L2 point.");
    expect(orbit()).toContain("An element set describes an orbit around Earth.");
    expect(orbit()).toContain("this craft is at Earth's L2 point.");
    vi.mocked(getSatellite).mockResolvedValue(detail({}, { place: null }));
    await reload();
    expect(card()).not.toContain("According to SATCAT");
    expect(orbit()).toContain("No GP elements on record.");
  });

  it("says how its time in orbit ended", async () => {
    const wreck = "It broke up in orbit on 2007-01-11, and SATCAT still lists it in orbit.";
    vi.mocked(getSatellite).mockResolvedValue(detail({}, { canonical_status: "DECAYED", ending: wreck }));
    await open("/resolver/10321");
    expect(card()).toContain(wreck);
    // one sentence says where and when, and an older API sends only the first
    const place = "landed on the Moon";
    vi.mocked(getSatellite).mockResolvedValue(detail({}, { place, ending: "It landed on the Moon on 2024-02-22." }));
    await reload();
    expect(card()).toContain("It landed on the Moon on 2024-02-22.");
    expect(card()).not.toContain("According to SATCAT");
    vi.mocked(getSatellite).mockResolvedValue(detail({}, { place }));
    await reload();
    expect(card()).toContain("According to SATCAT, it landed on the Moon.");
  });

  it("links a craft to its station, and a station to what is docked to it", async () => {
    const links = () =>
      [...host.querySelectorAll(".idhead__note a")].map((a) => [a.textContent, a.getAttribute("href")]);
    vi.mocked(getSatellite).mockResolvedValue({
      ...detail({}),
      docked_to: { satellite_id: 25544, name: "ISS (Zarya)" },
      docked: [],
    });
    await open("/resolver/13181526");
    expect(card()).toContain("According to SATCAT, it is docked to ISS (Zarya).");
    expect(links()).toContainEqual(["ISS (Zarya)", "/resolver/25544"]);
    vi.mocked(getSatellite).mockResolvedValue({
      ...detail({}),
      docked_to: null,
      docked: [
        { satellite_id: 26400, name: "Zvezda" },
        { satellite_id: 68992, name: "Soyuz MS-29" },
      ],
    });
    await reload();
    expect(card()).toContain("Docked to it, according to SATCAT: Zvezda, Soyuz MS-29");
    expect(links()).toContainEqual(["Soyuz MS-29", "/resolver/68992"]);
  });

  it("shows the orbit that a craft left as its last one around Earth, and no passes", async () => {
    const elements = { latest_elements: ELEMENTS };
    const passes = () => card().includes("See when it passes over you");
    const titles = () => [...host.querySelectorAll(".panel__title")].map((t) => t.textContent);
    vi.mocked(getSatellite).mockResolvedValue(detail(elements, { place: "is in orbit around the Moon" }));
    await open("/resolver/13181526");
    expect(titles()).toContain("Last orbit around Earth");
    expect(passes()).toBe(false);
    vi.mocked(getSatellite).mockResolvedValue(detail(elements, { place: null }));
    await reload();
    expect(titles()).toContain("Latest orbit");
    expect(passes()).toBe(true);
  });

  it("does without everything an older API does not send", async () => {
    await open("/resolver/10321");
    expect(host.querySelector(".idhead__name")!.textContent).toBe("Voyager 77-2");
    expect(card()).not.toMatch(/Also cataloged|predicts reentry|According to|undefined|null/);
  });
});

describe("the panels at the foot of the card", () => {
  const panel = (title: string) =>
    [...host.querySelectorAll(".panel")].find((p) => p.querySelector(".panel__title")!.textContent === title)!;

  it("names each identifier in the merge audit, so that its lines tell different things", async () => {
    const event = (id_type: string, id_value: string, source: string) => ({
      rule_fired: "norad_exact",
      score: 1,
      merged_at: "2026-07-08T04:25:55Z",
      details: { source, id_type, id_value },
    });
    vi.mocked(getSatellite).mockResolvedValue(
      detail({
        merge_events: [
          event("norad", "10321", "satcat"),
          event("name_gcat", "Voyager 77-2", "gcat"),
          { ...event("cospar", "1977-084A", "gcat"), rule_fired: "cospar_exact", details: { left_over: [1, 2] } },
        ],
      }),
    );
    await open("/resolver/10321");
    const lines = [...panel("Merge audit").querySelectorAll(".footnote")].map((l) => l.textContent);
    expect(lines[0]).toBe("10321 (norad, satcat) · rule norad_exact · score 1.000 · 2026-07-08 04:25 UTC");
    expect(lines[1]).toContain("Voyager 77-2 (name_gcat, gcat)");
    expect(lines[2]).toContain("Rule cospar_exact · score 1.000 · 2026-07-08 04:25 UTC1 detail");
  });

  it("gives the orbit in six cells with their units, and dates it once", async () => {
    vi.mocked(getSatellite).mockResolvedValue(detail({ latest_elements: ELEMENTS }));
    await open("/resolver/10321");
    expect(panel("Latest orbit").querySelector(".panel__meta")!.textContent).toBe(
      "element set of 2026-12-21 16:42 UTC",
    );
    expect([...host.querySelectorAll(".orbit__k")].map((k) => k.textContent)).toEqual([
      "Perigee (km)", "Apogee (km)", "Inclination", "Orbits per day", "Eccentricity", "Semi-major axis (km)",
    ]);
  });
});

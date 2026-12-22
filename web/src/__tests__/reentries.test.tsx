// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation, useNavigate, type NavigateFunction } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getUpcomingReentries } from "../api/client";
import type { UpcomingReentries, UpcomingReentry } from "../api/types";
import { countedFrom, coveredThrough, issuedLine, staleLine, weekDates, weekOf, weekWord } from "../lib/reentries";
import { Reentries } from "../views/Reentries";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

vi.mock("../api/client", async (original) => ({
  ...(await original<object>()),
  getUpcomingReentries: vi.fn(),
}));
const answers = vi.mocked(getUpcomingReentries);

const row = (norad: number, name: string, predicted_date: string, more: Partial<UpcomingReentry> = {}): UpcomingReentry => ({
  norad_id: norad,
  satellite_id: norad * 10,
  name,
  object_type: "PAYLOAD",
  owner: "SpaceX",
  owner_id: 1,
  predicted_date,
  msg_epoch: "2026-12-16T19:03:07+00:00",
  ...more,
});
/** Asked on Tuesday, December 22, in the order the API sends: payloads first, then by date. */
const SET: UpcomingReentries = {
  as_of: "2026-12-16",
  pulled_at: "2026-12-16T19:26:10+00:00",
  window_days: 60,
  predicted_through: "2027-02-20",
  counts: { payload: 4, rocket_body: 1, debris: 1, unknown: 1, starlink: 2 },
  rows: [
    row(1, "STARLINK-1009", "2026-12-22"),
    row(2, "RAVAN", "2026-12-27", { owner: "United States", owner_id: 7 }),
    row(3, "Starlink Group 4-18-43", "2027-01-03", { msg_epoch: "2026-12-09T20:39:32+00:00" }),
    row(4, "CUBESAT XI", "2027-02-01", { owner: null, owner_id: null }),
    row(5, "CZ-2C R/B", "2026-12-28", { object_type: "ROCKET_BODY", owner: "China", owner_id: 72 }),
    row(6, "STARLINK-7 DEB", "2026-12-23", { object_type: "DEBRIS" }),
    row(7, "OBJECT A", "2026-12-24", { object_type: null, satellite_id: null, owner: null, owner_id: null }),
  ],
};
const aged = (days: number): UpcomingReentries => {
  const day = (iso: string) => new Date(Date.parse(iso) + days * 86_400_000).toISOString().slice(0, 10);
  return { ...SET, predicted_through: day(SET.predicted_through) };
};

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
      <Route path="/reentries" element={<Reentries />} />
      <Route path="*" element={<p>elsewhere</p>} />
    </Routes>
  );
}
const open = async (at: string, set: UpcomingReentries = SET) => {
  answers.mockReset().mockResolvedValue(set);
  root = createRoot(host);
  await act(async () => root.render(<MemoryRouter initialEntries={[at]}><Shell /></MemoryRouter>));
};
const button = (text: string) =>
  [...host.querySelectorAll("button")].find((b) => b.textContent!.startsWith(text));
const press = (text: string) => act(async () => button(text)!.click());
/** Every group's heading with the names under it. */
const weeks = () =>
  [...host.querySelectorAll("tbody")].map((body) => [
    body.querySelector('th[scope="rowgroup"]')!.textContent,
    ...[...body.querySelectorAll("td:first-child")].map((td) => td.textContent),
  ]);
const names = () => weeks().flatMap(([, ...rest]) => rest);
const cells = (name: string) =>
  [...[...host.querySelectorAll("tbody tr")].find((tr) => tr.querySelector("td")?.textContent === name)!.children];

beforeEach(() => {
  host = document.createElement("div");
  document.body.append(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

describe("the page of predicted reentries", () => {
  it("lists every object by week, the soonest first", async () => {
    await open("/reentries");
    expect(weeks()).toEqual([
      ["This week, Dec 22 to 27 · 4 objects", "STARLINK-1009", "STARLINK-7 DEB", "OBJECT A", "RAVAN"],
      ["Next week, Dec 28 to Jan 3 · 2 objects", "CZ-2C R/B", "Starlink Group 4-18-43"],
      ["Feb 1 to 7 · 1 object", "CUBESAT XI"],
    ]);
  });

  it("links each object and its owner, and says where there is nothing to link", async () => {
    await open("/reentries");
    const [name, date, type, owner, norad, issued] = cells("RAVAN");
    expect(name.querySelector("a")!.getAttribute("href")).toBe("/resolver/20");
    expect(owner.querySelector("a")!.getAttribute("href")).toBe("/operators/7");
    expect([date, type, norad, issued].map((c) => c.textContent)).toEqual(["Dec 27", "Payload", "2", "Dec 16"]);
    // the prediction's own date, which is not the newest one's for every row
    expect(cells("Starlink Group 4-18-43")[5].textContent).toBe("Dec 9");
    expect(cells("CUBESAT XI")[3].textContent).toBe("no owner on record");
    expect(cells("OBJECT A")[3].textContent).toBe("not in the catalog graph yet");
    expect(host.querySelector('a[href*="null"]')).toBeNull();
  });

  it("says that these are predictions, whose they are and how old", async () => {
    await open("/reentries");
    expect(host.textContent).toContain("Space-Track predicts that 7 objects will reenter by February 14, 2027");
    expect(host.textContent).toContain("These are predictions issued by Space-Track, not reentries");
    expect(host.textContent).toContain(
      "The newest one here was issued 6 days ago, on December 16. Of the objects, 1 is only in an older set, as the last column shows.",
    );
  });

  it("reads an API from before it, which sends no owner ids", async () => {
    const rows = SET.rows.map(({ owner_id: _, ...rest }) => rest);
    await open("/reentries", { ...SET, rows });
    expect(cells("RAVAN")[3].textContent).toBe("United States");
    expect(host.querySelector('a[href^="/operators"]')).toBeNull();
  });
});

describe("its filters", () => {
  it("are kept in the address, and Back undoes them", async () => {
    await open("/reentries");
    await press("Payloads");
    expect(address).toBe("/reentries?type=payload");
    await press("Without Starlink");
    expect(address).toBe("/reentries?type=payload&starlink=hide");
    expect(names()).toEqual(["RAVAN", "CUBESAT XI"]);
    expect(host.querySelector("[role=status]")!.textContent).toBe("2 of 7 objects");
    await press("All");
    expect(address).toBe("/reentries?starlink=hide");
    // a piece of a Starlink is debris, as in the API's counts
    expect(names()).toEqual(["STARLINK-7 DEB", "OBJECT A", "RAVAN", "CZ-2C R/B", "CUBESAT XI"]);
    expect(button("Payloads")!.textContent).toBe("Payloads2");
    await act(async () => go(-3));
    expect(address).toBe("/reentries");
    expect(names()).toHaveLength(7);
    expect(host.querySelector("[role=status]")!.textContent).toBe("all 7 objects");
  });

  it("open as the address says, and ignore what it gets wrong", async () => {
    await open("/reentries?type=rocket_body&starlink=maybe");
    expect(names()).toEqual(["CZ-2C R/B"]);
    expect(button("Rocket bodies")!.getAttribute("aria-pressed")).toBe("true");
    expect(button("With Starlink")!.getAttribute("aria-pressed")).toBe("true");
  });

  it("offer no type that the set has nothing of, and say when nothing is left", async () => {
    const rows = SET.rows.filter((x) => x.name!.toLowerCase().startsWith("starlink"));
    await open("/reentries?type=payload&starlink=hide", { ...SET, rows });
    expect(button("Rocket bodies")).toBeUndefined();
    expect(host.querySelector("table")).toBeNull();
    expect(host.textContent).toContain(
      "None of the 3 objects fits this choice. Choose another type or include Starlink.",
    );
    // the debris goes, and only the satellites are left
    await act(async () => root.unmount());
    await open("/reentries?starlink=hide", { ...SET, rows: rows.slice(0, 2) });
    expect(host.textContent).toContain("Everything in this set is a Starlink satellite.");
  });
});

describe("a set that is empty or old", () => {
  it("says that nothing has been pulled yet", async () => {
    await open("/reentries", { ...SET, as_of: null, pulled_at: null, rows: [] });
    expect(host.textContent).toContain("No predictions yet");
    expect(host.textContent).toContain("have not been pulled yet");
  });

  it("says why a set can have nothing to list", async () => {
    await open("/reentries", { ...SET, rows: [] });
    expect(host.textContent).toContain("Nothing to list");
    expect(host.textContent).toContain("An object is left out when it has already come down");
  });

  it("warns once a weekly set is missing", async () => {
    await open("/reentries", aged(3));
    expect(host.textContent).not.toContain("none has reached this site");
    await act(async () => root.unmount());
    await open("/reentries", aged(4));
    expect(host.textContent).toContain(
      "Space-Track issues new predictions every week, and none has reached this site for 10 days. Objects may have come down since",
    );
    // after two months without a set the window has passed every date in it
    await act(async () => root.unmount());
    await open("/reentries", { ...aged(60), rows: [] });
    expect(host.textContent).toContain("Nothing to list");
    expect(host.textContent).toMatch(/none has reached this site for 66 days\.$/m);
  });
});

describe("weeks and ages", () => {
  it("run from Monday to Sunday, over the end of a month and of a year", () => {
    expect(["2026-12-21", "2026-12-27", "2026-12-28", "2027-01-03"].map(weekOf)).toEqual([
      "2026-12-21", "2026-12-21", "2026-12-28", "2026-12-28",
    ]);
    expect(weekDates("2026-12-28", "2026-12-22")).toBe("Dec 28 to Jan 3");
    expect(weekDates("2027-01-04", "2026-12-22")).toBe("Jan 4 to 10");
  });

  it("start the running week today, because no prediction is for the days before", () => {
    expect(weekDates("2026-12-21", "2026-12-22")).toBe("Dec 22 to 27");
    expect(weekDates("2026-12-21", "2026-12-27")).toBe("Dec 27");
    expect(weekWord("2026-12-21", "2026-12-27")).toBe("This week");
    expect(weekWord("2026-12-28", "2026-12-27")).toBe("Next week");
    expect(weekWord("2027-01-04", "2026-12-27")).toBeNull();
  });

  it("count from the day the API answered for, not from the visitor's clock", () => {
    expect(countedFrom(SET)).toBe("2026-12-22");
    const issued = (as_of: string | null) => issuedLine({ ...SET, as_of });
    expect(issued("2026-12-22")).toContain("The newest one here was issued today.");
    expect(issued("2026-12-21")).toContain("The newest one here was issued yesterday, on December 21.");
    expect(issued(null)).toContain("When they were issued is not on record.");
    expect(staleLine({ ...SET, as_of: null })).toBeNull();
  });

  it("end where the newest set does, not at the end of the API's window", () => {
    expect(SET.predicted_through).toBe("2027-02-20");
    expect(coveredThrough(SET)).toBe("2027-02-14");
    expect(coveredThrough({ ...SET, as_of: "2026-12-22" })).toBe("2027-02-20");
    expect(coveredThrough({ ...SET, as_of: null })).toBe("2027-02-20");
  });
});

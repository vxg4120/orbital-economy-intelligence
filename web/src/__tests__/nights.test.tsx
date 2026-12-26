// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, useLocation, useNavigate, type NavigateFunction } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { ApiError, getNight, getNights } from "../api/client";
import changesFixture from "../api/fixtures/changes.json";
import type { ChangesResponse, NightInNumbers, NightResponse } from "../api/types";
import { leftColumn } from "../components/Stories";
import "../views/Changes"; // App asks for it when its address is opened, and then it is there at once

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

vi.mock("../api/client", async (original) => ({
  ...(await original<object>()),
  getStats: () => new Promise(() => {}),
  getNights: vi.fn(),
  getNight: vi.fn(),
}));
const list = vi.mocked(getNights);
const one = vi.mocked(getNight);

/** 34 nights, the newest on January 3, 2027, and none at the turn of the year. */
const NIGHTS: NightInNumbers[] = Array.from({ length: 35 }, (_, i) =>
  new Date(Date.UTC(2027, 0, 3 - i)).toISOString().slice(0, 10),
)
  .filter((day) => day !== "2027-01-01")
  .map((as_of, i) => ({
    as_of,
    reloaded: [],
    cataloged: i === 0 ? 1204 : i,
    renamed: 0,
    status: 2,
    reentered: 1,
  }));

const none = { total: 0, payloads: 0, rows: [] };
const night = (day: string, more: Partial<NightResponse> = {}): NightResponse => {
  const c = changesFixture as ChangesResponse;
  return {
    ...c,
    as_of: day,
    told_at: `${day}T20:41:00Z`,
    earlier: "2026-10-15",
    later: "2026-10-17",
    ...more,
  };
};

let host: HTMLDivElement;
let root: Root;
let go: NavigateFunction;
let address: string;
function Address() {
  go = useNavigate();
  const here = useLocation();
  address = here.pathname + here.search;
  return null;
}
const open = async (at: string) => {
  root = createRoot(host);
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={[at]}>
        <Address />
        <App />
      </MemoryRouter>,
    ),
  );
};
const main = () => host.querySelector("main")!;
const link = (text: string) =>
  [...main().querySelectorAll("a")].find((a) => a.textContent!.trim() === text)!;
const rows = () =>
  [...main().querySelectorAll("tbody tr")].map((tr) => [...tr.children].map((cell) => cell.textContent));

beforeEach(() => {
  localStorage.setItem("oei_tour_done", "1");
  host = document.body.appendChild(document.createElement("div"));
  list.mockReset().mockImplementation(async (limit, offset = 0) => ({
    total: NIGHTS.length,
    rows: NIGHTS.slice(offset, offset + limit),
  }));
  one.mockReset().mockImplementation(async (day) => night(day));
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

describe("the list of nights", () => {
  it("has a line for each, under its month, with how many of each kind", async () => {
    await open("/changes");
    expect(rows().slice(0, 6)).toEqual([
      ["January 2027"],
      ["Jan 3", "1,204", "0", "2", "1"],
      ["Jan 2", "1", "0", "2", "1"],
      ["December 2026"],
      ["Dec 31", "2", "0", "2", "1"],
      ["Dec 30", "3", "0", "2", "1"],
    ]);
    expect(document.title).toBe("What changed, night by night · Orbital Economy Terminal");
  });

  it("does not call a night quiet on which a catalog was reloaded", async () => {
    const quiet = { cataloged: 0, renamed: 0, status: 0, reentered: 0 };
    list.mockResolvedValue({
      total: 3,
      rows: [
        { ...NIGHTS[0], ...quiet, reloaded: ["satcat", "gcat"] },
        { ...NIGHTS[1], ...quiet, status: 4, reloaded: ["gcat"] },
        { ...NIGHTS[2], ...quiet },
      ],
    });
    await open("/changes");
    expect(rows().filter((cells) => cells.length > 1)).toEqual([
      ["Jan 3 · SATCAT and GCAT reloaded", "—", "—", "—", "—"],
      ["Jan 2 · GCAT reloaded", "—", "—", "4", "—"],
      ["Dec 31", "0", "0", "0", "0"],
    ]);
  });

  it("leads to the page of a night, by the row and by its link", async () => {
    await open("/changes");
    expect(link("Jan 3").getAttribute("href")).toBe("/changes/2027-01-03");
    await act(async () => main().querySelector<HTMLElement>("tbody tr.is-link")!.click());
    expect(address).toBe("/changes/2027-01-03");
    expect(main().querySelector("h1")!.textContent).toBe("What changed on January 3, 2027");
  });

  it("goes on to the older ones, with the page in the address", async () => {
    await open("/changes");
    expect(main().querySelector(".pager [role='status']")!.textContent).toBe("1–30 of 34");
    await act(async () => [...main().querySelectorAll("button")].find((b) => /next/i.test(b.textContent!))!.click());
    expect(address).toBe("/changes?page=2");
    expect(list).toHaveBeenLastCalledWith(30, 30);
    expect(rows().map(([first]) => first)).toEqual(["December 2026", "Dec 3", "Dec 2", "Dec 1", "November 2026", "Nov 30"]);
  });

  it("names the feed", async () => {
    await open("/changes");
    expect(link("Atom feed").getAttribute("href")).toBe("/changes.xml");
  });

  it("says so before the first night, and past the last", async () => {
    await open("/changes?page=9");
    expect(main().textContent).toContain("Nothing on this page");
    expect(main().querySelector(".pager")!.textContent).toContain("34 total");
    await act(async () => root.unmount());
    list.mockResolvedValue({ total: 0, rows: [] });
    await open("/changes");
    expect(main().textContent).toContain("No night yet");
    expect(main().querySelector(".pager")).toBeNull();
  });
});

describe("the page of a night", () => {
  const lead = () => main().querySelector(".panel .story__lead")!.textContent;
  const beside = () => [...main().querySelectorAll("nav a")].map((a) => a.textContent);

  it("says what the night brought and lists all of it", async () => {
    const [first] = changesFixture.cataloged.rows;
    const many = Array.from({ length: 38 }, (_, i) => ({ ...first, satellite_id: 9000 + i, name: `NEW ${i}` }));
    one.mockResolvedValue(night("2026-10-16", { cataloged: { total: 38, payloads: 38, rows: many } }));
    await open("/changes/2026-10-16");
    expect(one).toHaveBeenCalledWith("2026-10-16");
    expect(document.title).toBe("What changed on October 16, 2026 · Orbital Economy Terminal");
    expect(lead()).toBe(
      "The catalogs read on October 16 brought 38 new objects, 3 new names, 3 changes of status and word of 4 objects that came down or broke up.",
    );
    expect(main().textContent).toContain("Newly cataloged 38");
    for (const { satellite_id } of many) {
      expect(main().querySelector(`a[href="/resolver/${satellite_id}"]`)).not.toBeNull();
    }
    // twenty stand open, and the other eighteen are a click away
    expect(main().querySelector("summary")!.textContent).toBe("18 more: Newly cataloged");
    expect(main().querySelectorAll("details a")).toHaveLength(18);
  });

  it("leads to the nights beside it and to all of them", async () => {
    await open("/changes/2026-10-16");
    expect(link("‹ Oct 15").getAttribute("href")).toBe("/changes/2026-10-15");
    expect(link("Oct 17 ›").getAttribute("href")).toBe("/changes/2026-10-17");
    expect(link("Every night").getAttribute("href")).toBe("/changes");
    one.mockResolvedValue(night("2027-01-01", { earlier: "2026-12-31", later: null }));
    await act(async () => go("/changes/2027-01-01"));
    expect(main().querySelector("h1")!.textContent).toBe("What changed on January 1, 2027");
    expect(beside()).toEqual(["Every night", "‹ Dec 31, 2026"]);
  });

  it("says what it is about and where the lists will be before it knows them, and nothing moves", async () => {
    let answer = (_: NightResponse) => {};
    one.mockReturnValue(new Promise((done) => (answer = done)));
    await open("/changes/2026-10-16");
    const parts = () => [...main().querySelectorAll(".view > *, .vhead > *, .panel__title")].map(
      (e) => (e.children.length > 0 ? e.className : e.textContent),
    );
    const before = parts();
    expect(before).toEqual(["vhead", "What changed on October 16, 2026", "nights", "panel", "Catalog reads"]);
    expect(beside()).toEqual(["Every night"]);
    await act(async () => answer(night("2026-10-16")));
    expect(parts()).toEqual(before);
    expect(beside()).toEqual(["Every night", "‹ Oct 15", "Oct 17 ›"]);
  });

  it("says since when these are the changes, when a day lies between two reads", async () => {
    const feeds = night("2026-10-16").feeds.map((f) => ({ ...f, since: "2026-10-13" }));
    one.mockResolvedValue(night("2026-10-16", { feeds }));
    await open("/changes/2026-10-16");
    expect(lead()).toMatch(/broke up\. These are the changes since October 13\.$/);
  });

  it("keeps a list open for the way back from one of its objects", async () => {
    const [first] = changesFixture.cataloged.rows;
    const many = Array.from({ length: 30 }, (_, i) => ({ ...first, satellite_id: 9000 + i, name: `NEW ${i}` }));
    one.mockImplementation(async (day) => night(day, { cataloged: { total: 30, payloads: 30, rows: many } }));
    await open("/changes/2026-10-16");
    const fold = () => main().querySelector<HTMLDetailsElement>("details")!;
    const turn = (open: boolean) =>
      act(async () => {
        fold().open = open;
        fold().dispatchEvent(new Event("toggle"));
      });
    expect(fold().open).toBe(false);
    await turn(true);
    // a link to the same night opens it as it is for everyone, and the next night has its own
    await act(async () => go("/changes/2026-10-16"));
    expect(fold().open).toBe(false);
    await act(async () => link("Oct 17 ›").click());
    expect(fold().open).toBe(false);
    await act(async () => go(-2));
    expect(fold().open).toBe(true);
    await act(async () => main().querySelector<HTMLElement>('a[href="/resolver/9025"]')!.click());
    expect(address).toBe("/resolver/9025");
    await act(async () => go(-1));
    expect(fold().open).toBe(true);
    // and one that was closed again stays closed
    await turn(false);
    await act(async () => go("/changes"));
    await act(async () => go(-1));
    expect(fold().open).toBe(false);
    // after a reload the list is as it was, and another night opened in this tab has its own
    await turn(true);
    for (const [day, was] of [["2026-10-17", false], ["2026-10-16", true]] as const) {
      await act(async () => root.unmount());
      await open(`/changes/${day}`);
      expect(fold().open).toBe(was);
    }
  });

  it("says so when nothing changed", async () => {
    one.mockResolvedValue(night("2026-10-16", { cataloged: none, renamed: none, status: none, reentered: none }));
    await open("/changes/2026-10-16");
    expect(lead()).toBe(
      "SATCAT, GCAT and Space-Track's decay messages brought no new object, name or status on October 16, and nothing came down or broke up.",
    );
    expect(main().querySelector(".changes")).toBeNull();
    expect(main().querySelector(".panel")!.textContent).toContain("is compared with an earlier one: SATCAT (October 16");
  });

  it("says only that much when every catalog was reloaded", async () => {
    const feeds = night("2026-10-16").feeds.map((f) => ({ ...f, opened: 5214, left_out: "bulk" as const }));
    one.mockResolvedValue(night("2026-10-16", { feeds, cataloged: none, renamed: none, status: none, reentered: none }));
    await open("/changes/2026-10-16");
    expect(lead()).toMatch(/^SATCAT changed 5,214 values at once\. That is a reload/);
    expect(main().querySelector(".panel__body")!.children).toHaveLength(1);
  });

  it("says that there is none on a day without a read", async () => {
    one.mockRejectedValue(new ApiError("404 no such night for /nights/2026-10-12", 404));
    await open("/changes/2026-10-12");
    expect(main().textContent).toContain("No night on that day");
    expect(link("Every night").getAttribute("href")).toBe("/changes");
  });

  it("can be asked again when the API did not answer", async () => {
    one.mockRejectedValueOnce(new Error("the API did not answer"));
    await open("/changes/2026-10-16");
    expect(main().textContent).toContain("Signal lost");
    await act(async () => [...main().querySelectorAll("button")].find((b) => b.textContent === "Retry")!.click());
    expect(main().textContent).toContain("Newly cataloged");
  });

  it.each(["2026-02-30", "2026-1-5", "yesterday", "2026-10-16x"])("is none for %s", async (day) => {
    await open(`/changes/${day}`);
    expect(main().querySelector("h1")!.textContent).toBe("Page not found");
    expect(one).not.toHaveBeenCalled();
  });
});

describe("two columns", () => {
  it("are cut where the longer one is the shortest", () => {
    expect(leftColumn([22, 4, 4, 5])).toBe(1);
    expect(leftColumn([7, 4, 4, 5])).toBe(2);
    expect(leftColumn([2, 3, 4, 22])).toBe(3);
    expect(leftColumn([5])).toBe(1);
    expect(leftColumn([])).toBe(0);
  });
});

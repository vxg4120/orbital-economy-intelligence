// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, useLocation, useNavigate, useNavigationType, type Location, type NavigateFunction } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readList, useListParams, writeList } from "../hooks/useListParams";
import { useSearchBox } from "../hooks/useSearchBox";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const BOARD = {
  limit: 100,
  sorts: ["fleet", "tto", "name"],
  naturalDir: (sort: string) => (sort === "fleet" ? ("desc" as const) : ("asc" as const)),
  reversible: true,
  filters: { kind: ["manufacturer", "bus"], slug: [] },
} as const;
const read = (search: string) => readList(new URLSearchParams(search), BOARD);
const plain = read("");

/** The address is the list: every value it gives is one the list knows, and nothing that is
    already the default is spelled out. */
describe("readList and writeList", () => {
  it("reads page, sort, direction, filters and search", () => {
    expect(read("?page=3&sort=tto&dir=desc&kind=bus&slug=spx&q=falcon")).toEqual({
      page: 3,
      sort: "tto",
      dir: "desc",
      q: "falcon",
      filters: { kind: "bus", slug: "spx" },
    });
  });

  it("falls back to the default for anything it does not know", () => {
    for (const page of ["0", "-1", "abc", "1.5", ""]) expect(read(`?page=${page}`).page).toBe(1);
    expect(read("?sort=nonsense&dir=sideways&kind=rocket")).toEqual(plain);
    expect(plain).toEqual({
      page: 1,
      sort: "fleet",
      dir: "desc",
      q: "",
      filters: { kind: "manufacturer", slug: "" },
    });
  });

  // the API answers 422 to an offset above a million
  it("stops at the last page the API accepts", () => {
    const { page } = read("?page=99999999999");
    expect((page - 1) * BOARD.limit).toBe(1_000_000);
  });

  it("ignores a direction on a list that has only one", () => {
    const { reversible: _, ...oneWay } = BOARD;
    expect(readList(new URLSearchParams("?sort=name&dir=desc"), oneWay).dir).toBe("asc");
  });

  it("writes nothing for the defaults, and reads back what it wrote", () => {
    expect(writeList(plain, BOARD).toString()).toBe("");
    const list = { page: 2, sort: "tto", dir: "desc", q: "a b", filters: { kind: "bus", slug: "" } } as const;
    const search = writeList(list, BOARD).toString();
    expect(search).toBe("kind=bus&sort=tto&dir=desc&q=a+b&page=2");
    expect(read(search)).toEqual(list);
  });

  it("gives one list one address, whatever was changed first", () => {
    const list = readList(new URLSearchParams("page=3&q=x&sort=name&kind=bus"), BOARD);
    const other = new URLSearchParams("q=x&kind=bus&page=3&sort=name");
    expect(writeList(list, BOARD, other).toString()).toBe(writeList(list, BOARD).toString());
  });

  it("leaves the rest of the address alone, and a filter that is spelled out in it", () => {
    const base = new URLSearchParams("lang=en&kind=manufacturer&page=7");
    expect(writeList({ ...plain, q: "x" }, BOARD, base).toString()).toBe("lang=en&kind=manufacturer&q=x");
  });
});

/** An operator's fleet is a list of its own on the page of the league, and each has a page. */
describe("a second list on the same page", () => {
  const FLEET = { limit: 50, filters: { status: ["", "ACTIVE", "DECAYED"] }, prefix: "fleet_" } as const;
  const address = new URLSearchParams("page=2&sort=tto&fleet_status=ACTIVE&fleet_page=3");

  it("is read from the names that start with its prefix", () => {
    expect(readList(address, FLEET)).toMatchObject({ page: 3, filters: { status: "ACTIVE" } });
    expect(readList(address, BOARD)).toMatchObject({ page: 2, sort: "tto" });
    expect(readList(new URLSearchParams("page=2&status=ACTIVE"), FLEET)).toMatchObject({
      page: 1,
      filters: { status: "" },
    });
  });

  it("is written without moving the first one, and the other way round", () => {
    const fleet = { ...readList(address, FLEET), page: 1, filters: { status: "DECAYED" } } as const;
    expect(writeList(fleet, FLEET, address).toString()).toBe("page=2&sort=tto&fleet_status=DECAYED");
    expect(writeList({ ...plain, page: 4 }, BOARD, address).toString()).toBe(
      "page=4&fleet_status=ACTIVE&fleet_page=3",
    );
  });
});

let list: ReturnType<typeof useListParams<typeof BOARD>>;
let box: ReturnType<typeof useSearchBox>;
let at: Location;
let how: string;
let go: NavigateFunction;
function Probe() {
  list = useListParams(BOARD);
  box = useSearchBox(list.q, list.search);
  at = useLocation();
  how = useNavigationType();
  go = useNavigate();
  return <input ref={box.ref} value={box.draft} onChange={(e) => box.setDraft(e.target.value)} />;
}

let host: HTMLDivElement;
let root: Root;
const open = (...entries: string[]) =>
  act(async () => root.render(<MemoryRouter initialEntries={entries}><Probe /></MemoryRouter>));
const change = (fn: () => void) => act(async () => fn());
const address = () => at.pathname + at.search;

beforeEach(() => {
  vi.useFakeTimers();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.useRealTimers();
});

describe("useListParams", () => {
  it("turns a page with a history entry, so Back returns to the page before", async () => {
    await open("/buses");
    await change(() => list.setOffset(100));
    expect([address(), how, list.offset]).toEqual(["/buses?page=2", "PUSH", 100]);
    await change(() => go(-1));
    expect([address(), list.offset]).toEqual(["/buses", 0]);
  });

  it("goes back to page one in the same step as any other change", async () => {
    await open("/buses?page=4");
    await change(() => list.set({ filters: { kind: "bus" } }));
    expect(address()).toBe("/buses?kind=bus");
  });

  it("starts a new column in its own direction and turns the active one around", async () => {
    await open("/buses?dir=asc");
    await change(() => list.sortBy("tto"));
    expect([address(), list.dir]).toEqual(["/buses?sort=tto", "asc"]);
    await change(() => list.sortBy("tto"));
    expect([address(), list.dir]).toEqual(["/buses?sort=tto&dir=desc", "desc"]);
    await change(() => list.sortBy("fleet"));
    expect(address()).toBe("/buses");
  });

  it("takes no history entry for choosing what is chosen already", async () => {
    await open("/buses?kind=manufacturer");
    const { key } = at;
    await change(() => list.set({ filters: { kind: "manufacturer" } }));
    expect(at.key).toBe(key);
  });

  it("carries the list on a row link, and spells out what the link names", async () => {
    await open("/buses?page=2&sort=tto&lang=en");
    expect(list.href("/buses/spx")).toBe("/buses/spx?sort=tto&page=2");
    expect(list.href("/buses/spx", { kind: "manufacturer" })).toBe("/buses/spx?sort=tto&page=2&kind=manufacturer");
    await change(() => go("/buses"));
    expect(list.href("/buses/spx")).toBe("/buses/spx");
  });

  it("keeps the detail open while the list beside it changes", async () => {
    await open("/buses/spx?kind=manufacturer");
    await change(() => list.setOffset(100));
    expect(address()).toBe("/buses/spx?kind=manufacturer&page=2");
  });

  // a debounced search fires after a chip was cleared: it must not bring the chip back
  it("builds a change on the address of the moment, not of the render it was made in", async () => {
    await open("/filings?slug=spx");
    const stale = list;
    await change(() => {
      list.set({ filters: { slug: "" } });
      stale.search("falcon");
    });
    expect(address()).toBe("/filings?q=falcon");
    await change(() => stale.set({ filters: { kind: "bus" } }));
    expect(address()).toBe("/filings?kind=bus&q=falcon");
  });

  it("keeps what the view stored in the history entry through a page turn", async () => {
    await open("/conflicts");
    await change(() => list.set({ filters: { kind: "bus" } }, { state: { pages: { status: 3 } } }));
    await change(() => list.setOffset(100));
    expect(at.state).toEqual({ pages: { status: 3 } });
  });
});

describe("useSearchBox", () => {
  const pause = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

  it("commits what was typed after a pause, over the same history entry", async () => {
    await open("/filings?page=3");
    await change(() => box.setDraft("f"));
    await pause(200);
    await change(() => box.setDraft("fa"));
    await pause(200);
    expect(address()).toBe("/filings?page=3");
    await pause(60);
    expect([address(), how]).toEqual(["/filings?q=fa", "REPLACE"]);
  });

  it("commits at once on Enter, and not a second time after the pause", async () => {
    await open("/filings");
    await change(() => box.setDraft("fa"));
    await change(() => box.commit());
    expect(address()).toBe("/filings?q=fa");
    const { key } = at;
    await pause(300);
    expect(at.key).toBe(key);
  });

  it("follows the address when it changes from outside, and drops the commit that was waiting", async () => {
    await open("/filings", "/filings?q=ku");
    await change(() => go("/filings?q=starlink"));
    expect(box.draft).toBe("starlink");
    await change(() => box.setDraft("starl"));
    await change(() => go(-1));
    expect(box.draft).toBe("ku");
    await pause(300);
    expect(address()).toBe("/filings?q=ku");
  });

  it("keeps the letters typed while its own commit is on the way", async () => {
    await open("/filings");
    await change(() => box.setDraft("fa"));
    await change(() => {
      box.commit();
      box.setDraft("fal");
    });
    expect(box.draft).toBe("fal");
    await pause(300);
    expect(address()).toBe("/filings?q=fal");
  });

  it("clears the box and takes the focus", async () => {
    await open("/filings?q=nothing");
    await change(() => box.clear());
    expect([address(), box.draft]).toEqual(["/filings", ""]);
    expect(document.activeElement).toBe(host.querySelector("input"));
  });
});

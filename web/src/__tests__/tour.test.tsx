// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { Link, MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { endTour } from "../lib/tour";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

// What the Overview has so far, and the code of a view that is still on its way.
const { overview, code } = vi.hoisted(() => {
  let arrive = () => {};
  const loaded = new Promise<void>((resolve) => (arrive = resolve));
  return { overview: { ready: true }, code: { loaded, arrive } };
});
vi.mock("../api/client", () => ({
  MOCK: false,
  REQUEST_TIMEOUT_MS: 30_000,
  getStats: () => new Promise(() => {}),
}));
vi.mock("../views/Overview", () => ({
  Overview: () => (
    <>
      <h1>What’s new</h1>
      {overview.ready ? <p data-tour="stats">stats</p> : null}
      <p data-tour="conflicts">
        <Link to="/conflicts">where the catalogs disagree</Link>
      </p>
      <Link to="/starlink">the Starlink page</Link>
    </>
  ),
}));
vi.mock("../components/Colophon", () => ({ Colophon: () => null }));
vi.mock("../views/Conflicts", () => ({ Conflicts: () => <h1>Conflicts</h1> }));
vi.mock("../views/Starlink", async () => {
  await code.loaded;
  return { Starlink: () => <h1>Starlink</h1> };
});

let host: HTMLDivElement;
let root: Root;
const pass = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
const open = async () => {
  await act(async () => root.render(<MemoryRouter><App /></MemoryRouter>));
  await vi.dynamicImportSettled();
  await pass(0);
};
const popovers = () => [...document.querySelectorAll(".driver-popover")];
/** The step on screen, as in "3 / 6", or null when no tour is open. */
const step = () => document.querySelector(".driver-popover-progress-text")?.textContent ?? null;
const click = async (selector: string) => {
  await act(async () => document.querySelector<HTMLElement>(selector)!.click());
  await pass(600); // one step moves to the next in 400 ms
};
const help = ".topbar__help";
const next = ".driver-popover-next-btn";
const panel = '[data-tour="conflicts"] a';

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  overview.ready = true;
  window.matchMedia = (() => ({ matches: false })) as unknown as typeof window.matchMedia;
  window.scrollTo = () => {};
  Element.prototype.scrollIntoView = () => {};
  // jsdom has no layout: everything in the document counts as drawn
  Element.prototype.getClientRects = function () {
    return (this.isConnected ? [{}] : []) as unknown as DOMRectList;
  };
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  endTour();
  host.remove();
  vi.useRealTimers();
});

/** The panel a step points at can be clicked, and the page that opens must not stay behind the
    overlay. */
describe("the tour and the page it points at", () => {
  it("is gone once a link of the panel in step 4 is followed, and the new heading has the focus", async () => {
    localStorage.setItem("oei_tour_done", "1");
    await open();
    document.querySelector<HTMLElement>(help)!.focus();
    await click(help);
    await click(next);
    await click(next);
    await click(next);
    expect(step()).toBe("4 / 6");
    expect(document.body.className).toContain("driver-active");
    // not every browser focuses a link that is clicked: the focus is still on the tour's own button
    expect(document.activeElement!.closest(".driver-popover")).not.toBeNull();
    await click(panel);
    expect(host.querySelector("h1")!.textContent).toBe("Conflicts");
    expect(popovers()).toHaveLength(0);
    expect(document.querySelector(".driver-overlay")).toBeNull();
    expect(document.body.className).toBe("");
    expect(document.activeElement).toBe(host.querySelector("h1"));
  });

  it("is opened again in place of the one that is still open", async () => {
    localStorage.setItem("oei_tour_done", "1");
    await open();
    await click(help);
    await click(next);
    await click(help);
    expect(popovers()).toHaveLength(1);
    expect(step()).toBe("1 / 6");
    expect(document.querySelectorAll(".driver-overlay")).toHaveLength(1);
  });
});

describe("the tour from the ? of a page", () => {
  afterEach(() => {
    window.history.replaceState(null, "", "/");
    vi.restoreAllMocks();
  });

  it("leaves out the steps whose panel only the Overview has", async () => {
    localStorage.setItem("oei_tour_done", "1");
    await open();
    host.querySelectorAll("[data-tour='stats'], [data-tour='conflicts']").forEach((e) => e.remove());
    window.history.replaceState(null, "", "/starlink");
    await click(help);
    expect(step()).toBe("1 / 4");
    await click(next);
    expect(document.querySelector(".driver-popover-title")!.textContent).toBe("Eleven sections");
    await click(next);
    expect(document.querySelector(".driver-popover-title")!.textContent).toBe("Start with the Resolver");
  });

  it("ends where it began, not at the panel far down the page that it showed", async () => {
    localStorage.setItem("oei_tour_done", "1");
    const to = vi.fn();
    window.scrollTo = to as unknown as typeof window.scrollTo;
    await open();
    vi.spyOn(window, "scrollY", "get").mockReturnValue(120);
    await click(help);
    to.mockClear();
    for (let i = 0; i < 4; i++) await click(next);
    expect(step()).toBe("5 / 6");
    expect(to).not.toHaveBeenCalled();
    await click(next);
    expect(step()).toBe("6 / 6");
    expect(to).toHaveBeenLastCalledWith(0, 120);
  });
});

/** The library focuses the first button of a step, which closes the tour, and at the end it gives
    the focus to a button of the step before, which is gone. */
describe("the tour with the keyboard alone", () => {
  it.each([["Done", 5, next], ["the × of a later step", 2, ".driver-popover-close-btn"]])(
    "has the focus on Next, and gives it back to the ? after %s",
    async (_, steps, end) => {
      localStorage.setItem("oei_tour_done", "1");
      await open();
      document.querySelector<HTMLElement>(help)!.focus();
      await click(help);
      expect(document.activeElement).toBe(document.querySelector(next));
      for (let i = 0; i < steps; i++) await click(next);
      expect(document.activeElement).toBe(document.querySelector(next));
      await click(end);
      expect(step()).toBeNull();
      expect(document.activeElement).toBe(document.querySelector(help));
    },
  );
});

describe("the tour of a first visit", () => {
  it("starts by itself once, when the page has its panels", async () => {
    await open();
    await pass(200);
    expect(step()).toBe("1 / 6");
    await click(".driver-popover-close-btn");
    expect(step()).toBeNull();
    await act(async () => root.unmount());
    root = createRoot(host);
    await open();
    await pass(200);
    expect(step()).toBeNull();
  });

  it("does not start over when the visitor has opened it while the page was loading", async () => {
    overview.ready = false;
    await open();
    await click(help);
    await click(next);
    expect(step()).toBe("2 / 6");
    host.querySelector("h1")!.setAttribute("data-tour", "stats"); // the panel arrives
    await pass(1_000);
    expect(popovers()).toHaveLength(1);
    expect(step()).toBe("2 / 6");
  });

  // the Overview stays in the document, hidden, while the code of the next page loads
  it("does not start over the next page when the visitor has left in the meantime", async () => {
    overview.ready = false;
    await open();
    await act(async () => [...host.querySelectorAll("a")].find((a) => a.textContent === "the Starlink page")!.click());
    host.querySelector("h1")!.setAttribute("data-tour", "stats");
    await pass(1_000);
    expect(host.textContent).toContain("Loading view");
    expect(step()).toBeNull();
    await act(async () => {
      code.arrive();
      await vi.dynamicImportSettled();
    });
    await pass(1_000);
    expect(host.querySelector("h1")!.textContent).toBe("Starlink");
    expect(step()).toBeNull();
  });
});

/** The library calls the thing it points at a button with something open, whatever it is. */
it("says nothing false of the panel that a step points at", async () => {
  localStorage.setItem("oei_tour_done", "1");
  await open();
  await click(help);
  const claims = () => [...document.querySelectorAll("[aria-expanded], [aria-haspopup]")];
  expect(step()).toMatch(/^1 /);
  expect(claims()).toEqual([]);
  await click(next);
  expect(document.querySelector('[data-tour="stats"]')!.className).toContain("driver-active-element");
  expect(claims()).toEqual([]);
});

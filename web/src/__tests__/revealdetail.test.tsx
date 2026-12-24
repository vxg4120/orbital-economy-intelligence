// @vitest-environment jsdom
import { act, StrictMode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useNavigate, useParams, useSearchParams, type NavigateFunction } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { useApi } from "../hooks/useApi";
import { needsReveal, useRevealDetail } from "../hooks/useRevealDetail";
import { useRouteScroll } from "../hooks/useRouteScroll";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

/** Answers the test gives by hand: `answer("list")`, `answer("detail 2")`. */
const waiting = new Map<string, () => void>();
const ask = (what: string) => new Promise<string>((resolve) => waiting.set(what, () => resolve(what)));
const answer = (what: string) =>
  act(async () => {
    waiting.get(what)!();
    waiting.delete(what);
  });

let go: NavigateFunction;
/** A list with a detail under it, as the resolver has it on a phone. */
function Hits() {
  go = useNavigate();
  const { id } = useParams();
  const page = useSearchParams()[0].get("page");
  const list = useApi(() => ask("list"), [page], { keep: true });
  const detail = useApi(() => (id ? ask(`detail ${id}`) : Promise.resolve(null)), [id]);
  const heading = useRevealDetail({
    id,
    ready: !list.loading && !detail.loading && detail.data !== null,
  });
  return (
    <>
      <input />
      <a href="#1">a link</a>
      <h1>Hits</h1>
      {detail.data ? <h2 ref={heading}>{detail.data}</h2> : null}
    </>
  );
}
function Shell() {
  useRouteScroll();
  return (
    <main>
      <Routes>
        <Route path="/resolver" element={<Hits />} />
        <Route path="/resolver/:id" element={<Hits />} />
        <Route path="*" element={<h1>Elsewhere</h1>} />
      </Routes>
    </main>
  );
}

let host: HTMLDivElement;
let root: Root;
/** where the heading is on the page, and what the window was asked to do */
let headingAt: number;
let still: boolean;
const scrolls: ScrollToOptions[] = [];
const open = (at: string) =>
  act(async () =>
    root.render(<StrictMode><MemoryRouter initialEntries={[at]}><Shell /></MemoryRouter></StrictMode>),
  );
const navigate = (to: string | number) => act(async () => (typeof to === "number" ? go(to) : go(to)));
const focused = () => document.activeElement!.textContent;

beforeEach(() => {
  headingAt = 3_651;
  still = false;
  scrolls.length = 0;
  waiting.clear();
  let y = 0;
  Object.defineProperty(window, "innerHeight", { configurable: true, value: 900 });
  Object.defineProperty(window, "scrollY", { configurable: true, get: () => y });
  Object.defineProperty(document.documentElement, "scrollHeight", { configurable: true, get: () => 6_000 });
  window.scrollTo = ((a: ScrollToOptions | number, b?: number) => {
    y = typeof a === "number" ? b! : a.top!;
    if (typeof a !== "number") scrolls.push(a);
  }) as typeof window.scrollTo;
  window.matchMedia = ((q: string) => ({ matches: still && q.includes("reduce") })) as typeof window.matchMedia;
  HTMLHeadingElement.prototype.getBoundingClientRect = () =>
    ({ top: headingAt - y, bottom: headingAt - y + 28 }) as DOMRect;
  Element.prototype.getClientRects = function () {
    return (this.isConnected ? [{}] : []) as unknown as DOMRectList;
  };
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

/** A heading counts as out of sight above the window, under the sticky bar, below the window, and on
    its last lines, where nobody would notice that something opened. */
describe("needsReveal", () => {
  it("measures the heading against what is left of the window", () => {
    expect(needsReveal(3_651, 3_679, 46, 900)).toBe(true); // the detail under a list
    expect(needsReveal(777, 805, 79, 780)).toBe(true); // Hubble's card on a phone
    expect(needsReveal(740, 768, 79, 780)).toBe(true);
    expect(needsReveal(20, 48, 46, 900)).toBe(true); // under the top bar
    expect(needsReveal(-300, -272, 46, 900)).toBe(true);
    expect(needsReveal(275, 303, 46, 900)).toBe(false); // the card beside the results
  });
});

describe("useRevealDetail", () => {
  // on a direct visit the list can land second, and it pushes the heading out of sight again
  it.each([
    ["the list", ["detail 1", "list"]],
    ["the detail", ["list", "detail 1"]],
  ])("shows a detail named in the address once %s has landed too", async (_, order) => {
    await open("/resolver/1?q=x");
    await answer(order[0]);
    expect(scrolls).toEqual([]);
    await answer(order[1]);
    expect(scrolls).toEqual([{ top: 3_651 - 24, behavior: "smooth" }]);
    expect(focused()).toBe("detail 1");
    expect(document.activeElement!.getAttribute("tabindex")).toBe("-1");
  });

  it("shows each picked row, and never the detail that is on its way out", async () => {
    await open("/resolver?q=x");
    await answer("list");
    await navigate("/resolver/1?q=x");
    expect(scrolls).toEqual([]);
    await answer("detail 1");
    expect(focused()).toBe("detail 1");
    window.scrollTo(0, 0);
    scrolls.length = 0;
    // in the render that changes the id the old detail is still there, and still "ready"
    await navigate("/resolver/2?q=x");
    expect(scrolls).toEqual([]);
    await answer("detail 2");
    expect(scrolls).toHaveLength(1);
    expect(focused()).toBe("detail 2");
  });

  it("counts what is under the bar at the top as out of sight, and leaves the bar its room", async () => {
    const bar = document.createElement("div");
    bar.className = "topbar";
    bar.getBoundingClientRect = () => ({ top: 0, bottom: 46 }) as DOMRect;
    document.body.append(bar);
    headingAt = 45; // half a line is under it
    await open("/resolver/1?q=x");
    await answer("list");
    await answer("detail 1");
    expect(scrolls.map((s) => s.top)).toEqual([45 - 46 - 24]);
    bar.remove();
  });

  it("focuses a heading that is in sight without moving the window", async () => {
    headingAt = 275;
    await open("/resolver/1?q=x");
    await answer("list");
    await answer("detail 1");
    expect(scrolls).toEqual([]);
    expect(focused()).toBe("detail 1");
  });

  it("jumps instead of gliding for a visitor who asked for less motion", async () => {
    still = true;
    await open("/resolver/1?q=x");
    await answer("list");
    await answer("detail 1");
    expect(scrolls[0].behavior).toBe("auto");
  });

  it("shows the open detail again when its row is picked again, but not when the list is paged", async () => {
    await open("/resolver/1?q=x");
    await answer("list");
    await answer("detail 1");
    window.scrollTo(0, 0);
    scrolls.length = 0;
    await navigate("/resolver/1?q=x&page=2");
    await answer("list");
    expect(scrolls).toEqual([]);
    await navigate("/resolver/1?q=x&page=2");
    expect(scrolls).toHaveLength(1);
  });

  it("leaves the window where the route scroll put a visitor who came back", async () => {
    await open("/resolver/1?q=x");
    await answer("list");
    await answer("detail 1");
    window.scrollTo(0, 1_000); // back up in the list
    await act(async () => window.dispatchEvent(new Event("scroll")));
    await navigate("/conflicts");
    expect(window.scrollY).toBe(0);
    scrolls.length = 0;
    await navigate(-1);
    await answer("detail 1");
    await answer("list");
    expect(scrolls).toEqual([]);
    expect(window.scrollY).toBe(1_000);
    expect(focused()).not.toBe("detail 1");
  });

  // a Link to the address that is open already replaces the entry instead of adding one
  it("shows the detail to a visitor who came back to it, once its row is picked again", async () => {
    await open("/resolver/1?q=x");
    await answer("list");
    await answer("detail 1");
    window.scrollTo(0, 0);
    await act(async () => window.dispatchEvent(new Event("scroll")));
    await navigate("/conflicts");
    await navigate(-1);
    await answer("list");
    await answer("detail 1");
    scrolls.length = 0;
    window.dispatchEvent(new Event("pointerdown"));
    await act(async () => go("/resolver/1?q=x", { replace: true }));
    expect(scrolls).toHaveLength(1);
    expect(focused()).toBe("detail 1");
  });

  it("does not move the window back under a visitor who has scrolled meanwhile", async () => {
    await open("/resolver/1?q=x");
    window.scrollTo(0, 400);
    await answer("list");
    await answer("detail 1");
    expect([window.scrollY, scrolls, focused()]).toEqual([400, [], "detail 1"]);
    await navigate("/resolver/2?q=x");
    window.scrollTo(0, 900);
    await answer("detail 2");
    expect([window.scrollY, scrolls, focused()]).toEqual([900, [], "detail 2"]);
    // the next pick is shown again, from where the visitor is
    await navigate("/resolver/3?q=x");
    await answer("detail 3");
    expect(scrolls).toHaveLength(1);
  });

  it.each([
    ["50 px are a step of the reader's", 50, 0],
    ["5 px are not: a browser moves a page by that much itself when something above gets another height", 5, 1],
  ])("knows who has moved the window: %s", async (_what, by, shown) => {
    await open("/resolver/1?q=x");
    window.scrollTo(0, by);
    await answer("list");
    await answer("detail 1");
    expect(scrolls).toHaveLength(shown);
  });

  it("does not either where they had scrolled before the app was there", async () => {
    window.scrollTo(0, 400);
    await open("/resolver/1?q=x");
    await answer("list");
    await answer("detail 1");
    expect([window.scrollY, scrolls, focused()]).toEqual([400, [], "detail 1"]);
  });

  it.each(["input", "a"])("does not pull a visitor away from the %s they moved on to meanwhile", async (control) => {
    await open("/resolver?q=x");
    await answer("list");
    await navigate("/resolver/1?q=x");
    host.querySelector<HTMLElement>(control)!.focus();
    await answer("detail 1");
    expect(scrolls).toEqual([]);
    expect(document.activeElement!.localName).toBe(control);
  });

  it("does not either on the page they came to first", async () => {
    await open("/resolver/1?q=x");
    await answer("list");
    host.querySelector("a")!.focus();
    await answer("detail 1");
    expect(scrolls).toEqual([]);
    expect(focused()).toBe("a link");
  });
});

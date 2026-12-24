// @vitest-environment jsdom
import { act, StrictMode, useLayoutEffect } from "react";
import { createRoot, type Root } from "react-dom/client";
import { Link, MemoryRouter, useLocation, useNavigate, useParams, type NavigateFunction } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { ScrollList } from "../components/ScrollList";
import { useApi } from "../hooks/useApi";
import { scrollRule } from "../hooks/useRouteScroll";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

/* jsdom has no layout, so the page is a height and a position. Like a browser, it cuts the
   position to a page that got shorter, and it tells the listeners a frame later. */
const VIEW = 700;
const page = { height: VIEW, y: 0 };
const max = () => Math.max(0, page.height - VIEW);
function moveTo(y: number) {
  const next = Math.min(Math.max(0, y), max());
  if (next === page.y) return;
  page.y = next;
  requestAnimationFrame(() => window.dispatchEvent(new Event("scroll")));
}
function setHeight(height: number) {
  page.height = height;
  moveTo(page.y);
}
const frame = (ms = 17) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
/** Time for a view to answer, and the frame after it (React renders when act returns). */
const answer = async (ms = 400) => {
  await frame(ms);
  await frame();
};
/** The reader scrolls, and the browser reports it. */
const scrollBy = async (y: number) => {
  moveTo(y);
  await frame();
};

let go: NavigateFunction;
/** A view: a heading, a link to everywhere, and the height it has while it loads. */
function Stand({ title, height }: { title: string; height: number }) {
  go = useNavigate();
  useLayoutEffect(() => setHeight(height), [height]);
  return (
    <>
      <h1>{title}</h1>
      <Link to="/conflicts">conflicts</Link>
      <Link to="/review/5">case 5</Link>
      <Link to="/review/slow">case slow</Link>
    </>
  );
}
/** Like a review case, and it has a gap for its name while it loads, as an operator's page: it stays
    mounted between two cases, and shows the old one for a render. */
function Case() {
  const { caseId } = useParams();
  const wait = caseId === "slow" ? 5_000 : 300;
  const load = () => new Promise<string>((resolve) => setTimeout(() => resolve(`Case ${caseId}`), wait));
  const { data } = useApi(load, [caseId]);
  return (
    <>
      {data ? <Stand title={data} height={2000} /> : <h1 data-arriving />}
      <button>Next</button>
    </>
  );
}

/** Like the resolver: a hit opens beside the hits, which stay until those of another search are there. */
function Hits() {
  const q = new URLSearchParams(useLocation().search).get("q");
  const search = () => new Promise<string>((resolve) => setTimeout(() => resolve(`hits of ${q}`), 300));
  const { data } = useApi(search, [q], { keep: true });
  return (
    <>
      <Stand title="Resolver" height={VIEW} />
      {data ? <ScrollList of={data}><li>{data}</li></ScrollList> : null}
    </>
  );
}

vi.mock("../api/client", () => ({
  MOCK: false,
  REQUEST_TIMEOUT_MS: 30_000,
  getStats: () => new Promise(() => {}),
}));
vi.mock("../lib/tour", () => ({ endTour: () => {}, maybeAutoStartTour: () => {}, startTour: () => {} }));
vi.mock("../components/Colophon", async () => {
  const { Link } = await import("react-router-dom");
  return { Colophon: () => <div className="colophon"><Link to="/filings">pending filings</Link></div> };
});
vi.mock("../views/Overview", () => ({ Overview: () => <Stand title="Overview" height={VIEW} /> }));
vi.mock("../views/Conflicts", () => ({ Conflicts: () => <Stand title="Conflicts" height={888} /> }));
vi.mock("../views/Operators", () => ({ Operators: () => <Stand title="Operators" height={4783} /> }));
vi.mock("../views/Resolver", () => ({ Resolver: Hits }));
vi.mock("../views/ReviewCase", () => ({ ReviewCase: Case }));
vi.mock("../views/Filings", () => ({ Filings: () => <Stand title="Filings" height={3000} /> }));

let host: HTMLDivElement;
let root: Root | null = null;

const mount = async (at: string[]) => {
  root = createRoot(host);
  // StrictMode as in main.tsx: it runs every effect twice when a component mounts
  await act(async () =>
    root!.render(<StrictMode><MemoryRouter initialEntries={at}><App /></MemoryRouter></StrictMode>),
  );
  await vi.dynamicImportSettled();
  await frame();
};
const unmount = async () => {
  await act(async () => root?.unmount());
  root = null;
};
const navigate = async (to: string | number) => {
  await act(async () => (typeof to === "number" ? go(to) : go(to)));
  await vi.dynamicImportSettled();
};
const follow = async (text: string) => {
  const link = [...host.querySelectorAll<HTMLElement>("main a, .rail a")].find((a) => a.textContent!.includes(text))!;
  link.focus();
  await act(async () => link.click());
  await vi.dynamicImportSettled();
  await frame();
};
const loadedBy = (type: string) =>
  Object.defineProperty(performance, "getEntriesByType", { configurable: true, value: () => [{ type }] });

beforeEach(() => {
  vi.useFakeTimers();
  sessionStorage.clear();
  Object.assign(page, { height: VIEW, y: 0 });
  Object.defineProperty(window, "innerHeight", { configurable: true, value: VIEW });
  Object.defineProperty(window, "scrollY", { configurable: true, get: () => page.y });
  Object.defineProperty(document.documentElement, "scrollHeight", { configurable: true, get: () => page.height });
  window.scrollTo = ((_x: number, y: number) => moveTo(y)) as typeof window.scrollTo;
  Element.prototype.scrollIntoView = () => {};
  // everything in the document counts as drawn
  Element.prototype.getClientRects = function () {
    return (this.isConnected ? [{}] : []) as unknown as DOMRectList;
  };
  loadedBy("navigate");
  host = document.createElement("div");
  document.body.append(host);
});
afterEach(async () => {
  await unmount();
  host.remove();
  vi.useRealTimers();
});

/** What a route change does to the window: a link opens the next page at its top, a change on the
    same page moves nothing, and Back returns. */
describe("scrollRule", () => {
  it("opens another page at the top", () => {
    expect(scrollRule("PUSH", "/", "/conflicts")).toBe("top");
    expect(scrollRule("PUSH", "/conflicts", "/resolver/45876")).toBe("top");
    expect(scrollRule("PUSH", "/review/3", "/review/4")).toBe("top");
    expect(scrollRule("PUSH", "/operators/1", "/operators")).toBe("top");
    expect(scrollRule("PUSH", "/operators/1", "/buses/spx")).toBe("top");
    expect(scrollRule("REPLACE", "/", "/conflicts")).toBe("top");
  });
  it("opens an item of a list at the top of its page, and the one that is open again", () => {
    expect(scrollRule("PUSH", "/operators?page=2", "/operators/1?page=2")).toBe("top");
    expect(scrollRule("PUSH", "/operators/1?page=2", "/operators/2?page=2")).toBe("top");
    expect(scrollRule("PUSH", "/buses", "/buses/spx")).toBe("top");
    // a maker and its bus, and the row of the open one, whose address had left the kind out
    expect(scrollRule("PUSH", "/buses/iceye?kind=manufacturer", "/buses/iceye?kind=bus")).toBe("top");
    expect(scrollRule("PUSH", "/buses/spx", "/buses/spx?kind=manufacturer&page=2")).toBe("top");
    expect(scrollRule("PUSH", "/resolver/20580", "/resolver/25544")).toBe("top"); // a craft and its station
    expect(scrollRule("REPLACE", "/operators/1?page=2", "/operators/1?page=2")).toBe("top");
    expect(scrollRule("REPLACE", "/conflicts", "/conflicts")).toBe("top");
  });
  it("stays for a change of the query, and for a hit picked in the resolver's search", () => {
    expect(scrollRule("PUSH", "/conflicts", "/conflicts?tab=decay")).toBe("stay");
    expect(scrollRule("PUSH", "/operators/1", "/operators/1?page=2")).toBe("stay");
    expect(scrollRule("PUSH", "/buses", "/buses?kind=bus")).toBe("stay");
    expect(scrollRule("PUSH", "/buses/spx?kind=manufacturer", "/buses/spx?kind=manufacturer&page=2")).toBe("stay");
    expect(scrollRule("REPLACE", "/resolver/", "/resolver?q=iss")).toBe("stay");
    expect(scrollRule("PUSH", "/resolver?q=iss", "/resolver/25544?q=iss")).toBe("stay");
    expect(scrollRule("PUSH", "/resolver/25544?q=iss", "/resolver/49044?q=iss")).toBe("stay");
    expect(scrollRule("REPLACE", "/resolver/25544?q=iss", "/resolver/25544?q=iss")).toBe("stay");
  });
  it("returns on every step through the history", () => {
    expect(scrollRule("POP", "/conflicts", "/")).toBe("return");
    expect(scrollRule("POP", "/operators/2", "/operators/1")).toBe("return");
    expect(scrollRule("POP", "/conflicts", "/conflicts")).toBe("return");
  });
});

describe("the window across navigations", () => {
  it("opens a followed link at the top", async () => {
    await mount(["/"]);
    setHeight(11_224);
    await scrollBy(9_157);
    await follow("conflicts");
    expect(host.querySelector("h1")!.textContent).toBe("Conflicts");
    expect(window.scrollY).toBe(0);
  });

  // 9,157 and not 188: the next page had already cut the window to its own height
  it("goes back to the place that was left, once the page is tall enough", async () => {
    await mount(["/"]);
    setHeight(11_224);
    await scrollBy(9_157);
    await follow("conflicts");
    await navigate(-1);
    await frame(400);
    expect(window.scrollY).toBe(0); // the panels are still loading
    setHeight(11_224);
    await frame();
    expect(window.scrollY).toBe(9_157);
  });

  it("finds the place again when a panel above it lands late", async () => {
    await mount(["/"]);
    setHeight(11_224);
    await scrollBy(4_000);
    await follow("conflicts");
    await navigate(-1);
    setHeight(9_000);
    await frame();
    expect(window.scrollY).toBe(4_000);
    // the browser keeps what is on screen in place, so the late panel pushes the window down
    page.height = 11_224;
    moveTo(6_224);
    await frame(34);
    expect(window.scrollY).toBe(4_000);
  });

  it("counts a page that came back a few lines shorter as tall enough", async () => {
    await mount(["/"]);
    setHeight(11_224);
    await scrollBy(10_524); // its very end
    await follow("conflicts");
    await navigate(-1);
    setHeight(11_190);
    await frame();
    expect(window.scrollY).toBe(10_490);
  });

  // a view that rewrites its own address as it opens, or a search being typed
  it("goes on returning when the address of the page is only rewritten", async () => {
    await mount(["/"]);
    setHeight(11_224);
    await scrollBy(9_157);
    await follow("conflicts");
    await navigate(-1);
    await act(async () => go("/?day=today", { replace: true }));
    setHeight(11_224);
    await frame();
    expect(window.scrollY).toBe(9_157);
  });

  it("lets go of the place after about two seconds", async () => {
    await mount(["/"]);
    setHeight(11_224);
    await scrollBy(9_157);
    await follow("conflicts");
    await navigate(-1);
    await frame(2_300);
    setHeight(11_224);
    await frame(100);
    expect(window.scrollY).toBe(0);
  });

  it("lets go of the place as soon as the reader scrolls", async () => {
    for (const sign of [
      new WheelEvent("wheel", { deltaY: 120 }),
      new KeyboardEvent("keydown", { key: "PageDown" }),
      new Event("touchmove"),
      new Event("pointerdown"),
    ]) {
      await mount(["/"]);
      setHeight(11_224);
      await scrollBy(9_157);
      await follow("conflicts");
      await navigate(-1);
      window.dispatchEvent(sign);
      setHeight(11_224);
      await frame(100);
      expect(window.scrollY).toBe(0);
      await unmount();
    }
  });

  // a trackpad's swipe back keeps sending sideways wheel events to the page it opened
  it("does not take a sideways swipe, or a letter, for a scroll", async () => {
    await mount(["/"]);
    setHeight(11_224);
    await scrollBy(9_157);
    await follow("conflicts");
    await navigate(-1);
    window.dispatchEvent(new WheelEvent("wheel", { deltaX: -40, deltaY: 2 }));
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Alt" }));
    setHeight(11_224);
    await frame();
    expect(window.scrollY).toBe(9_157);
  });

  it("keeps the place of a page that was left again before it had loaded", async () => {
    await mount(["/"]);
    setHeight(11_224);
    await scrollBy(9_157);
    await follow("conflicts");
    await navigate(-1);
    await frame();
    await navigate(1);
    await navigate(-1);
    setHeight(11_224);
    await frame();
    expect(window.scrollY).toBe(9_157);
  });

  it("moves nothing for a page of a list, and opens a picked row at the top", async () => {
    await mount(["/operators"]);
    await scrollBy(3_600);
    await navigate("/operators?page=2");
    await frame(100);
    expect(window.scrollY).toBe(3_600);
    await navigate("/operators/1?page=2");
    await frame(100);
    expect(window.scrollY).toBe(0);
    await scrollBy(3_600);
    await act(async () => go("/operators/1?page=2", { replace: true })); // the open row again
    expect(window.scrollY).toBe(0);
    await navigate(-1);
    await frame(100);
    expect(window.scrollY).toBe(3_600);
  });

  it("returns after a reload, but not on a fresh visit to the same address", async () => {
    const leaveAndLoad = async (type: string) => {
      await mount(["/operators"]);
      await scrollBy(3_600);
      window.dispatchEvent(new Event("pagehide"));
      await unmount();
      Object.assign(page, { height: VIEW, y: 0 });
      loadedBy(type);
      await mount(["/operators"]);
      const y = window.scrollY;
      await unmount();
      return y;
    };
    expect(await leaveAndLoad("reload")).toBe(3_600);
    expect(await leaveAndLoad("navigate")).toBe(0);
  });

  it("takes the scroll over from the browser", async () => {
    window.history.scrollRestoration = "auto";
    await mount(["/"]);
    expect(window.history.scrollRestoration).toBe("manual");
  });
});

/** The link that was followed is gone with its page, so the new heading takes the focus. */
/** Only the window's place came back: whoever had opened the fortieth hit had the first ones before
    them again, and looked for theirs. */
describe("a list that scrolls by itself", () => {
  const list = () => host.querySelector<HTMLElement>(".results")!;
  const scrolled = async (y: number) => {
    list().scrollTop = y;
    list().dispatchEvent(new Event("scroll"));
    await frame();
  };
  const now = () => [list().textContent, list().scrollTop];

  it("is found where it was left, and another search begins at its first hit", async () => {
    await mount(["/resolver?q=star"]);
    await answer();
    await scrolled(900);
    await navigate("/resolver?q=moon");
    await answer(100);
    expect(now()).toEqual(["hits of star", 900]); // the others are not there yet
    await answer();
    expect(now()).toEqual(["hits of moon", 0]);
    await scrolled(70);
    await navigate("/conflicts");
    await navigate(-1);
    await answer();
    expect(now()).toEqual(["hits of moon", 70]);
    await navigate(-1);
    await answer();
    expect(now()).toEqual(["hits of star", 900]);
  });

  it("stays where it is when a hit opens beside it, and each step has its own place", async () => {
    await mount(["/resolver?q=star"]);
    await answer();
    await scrolled(600);
    await navigate("/resolver/5?q=star");
    await answer();
    expect(now()).toEqual(["hits of star", 600]);
    await navigate("/conflicts"); // nobody has moved the list since
    await navigate(-1);
    await answer();
    expect(now()).toEqual(["hits of star", 600]);
    await scrolled(40);
    await navigate(-1);
    await answer();
    expect(now()).toEqual(["hits of star", 600]);
    await navigate(1);
    await answer();
    expect(now()).toEqual(["hits of star", 40]);
  });

  it.each([
    ["is found after a reload", "reload", 900],
    ["begins at its first hit on a fresh visit to the same address", "navigate", 0],
  ])("%s", async (_, type, place) => {
    await mount(["/resolver?q=star"]);
    await answer();
    await scrolled(900);
    window.dispatchEvent(new Event("pagehide"));
    await unmount();
    loadedBy(type);
    await mount(["/resolver?q=star"]);
    await answer();
    expect(now()).toEqual(["hits of star", place]);
  });
});

describe("the focus after a followed link", () => {
  const focused = () => document.activeElement!.textContent;

  it("goes to the heading of the new page, without scrolling", async () => {
    await mount(["/"]);
    await follow("conflicts");
    expect(document.activeElement!.tagName).toBe("H1");
    expect(focused()).toBe("Conflicts");
    expect(document.activeElement!.getAttribute("tabindex")).toBe("-1");
    expect(window.scrollY).toBe(0);
  });

  it("stays on a link that is still there", async () => {
    await mount(["/"]);
    await follow("Conflicts");
    await frame(500);
    expect(document.activeElement!.className).toContain("navlink");
    expect(focused()).toContain("Conflicts");
  });

  // the view stays mounted, and its old heading goes one render after the address has changed
  it("waits for the heading of the next case, and never lands on the old one", async () => {
    await mount(["/review/3"]);
    await answer();
    const headings: string[] = [];
    host.addEventListener("focusin", (e) => {
      if (e.target instanceof HTMLHeadingElement) headings.push(e.target.textContent!);
    });
    await navigate("/review/4"); // the j key: nothing had the focus
    await answer();
    await follow("case 5"); // a link: it had the focus, and goes with the case
    await answer();
    expect(focused()).toBe("Case 5");
    expect(headings).toEqual(["Case 4", "Case 5"]);
  });

  // the colophon is drawn under every page: its link is still there too, thousands of pixels down
  it("goes to the heading from a link of the colophon", async () => {
    await mount(["/"]);
    await follow("pending filings");
    expect(focused()).toBe("Filings");
  });

  it("goes to a heading that takes five seconds to come, and only once", async () => {
    await mount(["/"]);
    await follow("case slow");
    await answer(4_900);
    expect(document.activeElement).toBe(document.body);
    await answer(200);
    expect(focused()).toBe("Case slow");
    await frame();
    // a click on the text of the page takes the focus away, and it stays away
    (document.activeElement as HTMLElement).blur();
    await answer(1_000);
    expect(document.activeElement).toBe(document.body);
  });

  it("stays on a button that outlives the case, for as long as it is there", async () => {
    await mount(["/review/3"]);
    await answer();
    const next = [...host.querySelectorAll("button")].find((b) => b.textContent === "Next")!;
    next.focus();
    await navigate("/review/4");
    await answer();
    expect(host.querySelector("h1")!.textContent).toBe("Case 4");
    expect(document.activeElement).toBe(next);
    next.remove(); // as Submit does with its case, a moment after the address has changed
    await frame();
    expect(focused()).toBe("Case 4");
  });

  it("does not take it from a field the reader has moved into", async () => {
    await mount(["/review/3"]);
    await answer();
    await navigate("/review/4");
    const field = document.createElement("input");
    host.querySelector("main")!.append(field);
    field.focus();
    await answer();
    expect(document.activeElement).toBe(field);
  });
});

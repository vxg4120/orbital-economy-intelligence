// @vitest-environment jsdom
import { act, Suspense } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fetchAhead } from "../lib/fetchAhead";
import { lazyView } from "../lib/lazyView";
import { loadNewVersion } from "../lib/newVersion";
import { PAGES } from "../pages";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const tab = vi.hoisted(() => ({ reloading: false }));
vi.mock("../lib/newVersion", () => ({
  loadNewVersion: vi.fn(),
  get reloading() {
    return tab.reloading;
  },
}));

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  vi.mocked(loadNewVersion).mockClear();
});

describe("a link to another page", () => {
  const load = (path: string) => vi.spyOn(PAGES[path].View, "load").mockResolvedValue(undefined);
  const point = (html: string, kind: string, at = "b") => {
    host.innerHTML = html;
    window.addEventListener(kind, fetchAhead);
    host.querySelector(at)!.dispatchEvent(new Event(kind, { bubbles: true }));
    window.removeEventListener(kind, fetchAhead);
  };

  it.each(["pointerover", "focusin"])("has the page's script fetched on %s", (kind) => {
    const [operator, buses] = [load("/operators/:operatorId"), load("/buses")];
    point('<a href="/operators/7?fleet_page=2"><b>SpaceX</b></a>', kind);
    expect(operator).toHaveBeenCalledTimes(1);
    expect(buses).not.toHaveBeenCalled();
  });

  it("may stand anywhere in the row of a table that opens its page", () => {
    const operator = load("/operators/:operatorId");
    const row = (attributes: string) =>
      `<table><tr ${attributes}><td><a href="/operators/7">SpaceX</a></td><td><b>9,400</b></td></tr></table>`;
    point(row(""), "pointerover");
    expect(operator).not.toHaveBeenCalled();
    point(row('tabindex="0"'), "pointerover");
    expect(operator).toHaveBeenCalledTimes(1);
    point(row('tabindex="0"'), "focusin", "tr");
    expect(operator).toHaveBeenCalledTimes(2);
  });

  it("does nothing when it leads elsewhere, and nothing else does anything either", () => {
    const loads = Object.keys(PAGES).map(load);
    point('<a href="https://example.org/operators">elsewhere</a>', "pointerover", "a");
    point("<b>no link</b>", "pointerover");
    for (const l of loads) expect(l).not.toHaveBeenCalled();
  });

  it("keeps to itself that the script did not come", async () => {
    const view = PAGES["/buses"].View;
    const own = view.load;
    let asked = 0;
    // no spy, which would take the error itself: vitest fails on one that nobody takes
    view.load = async () => {
      asked += 1;
      throw new Error("offline");
    };
    point('<a href="/buses">Buses</a>', "pointerover", "a");
    view.load = own;
    await new Promise((resolve) => setTimeout(resolve));
    expect(asked).toBe(1);
    expect(loadNewVersion).not.toHaveBeenCalled();
  });
});

describe("a view whose script does not come", () => {
  const stopped = () => vi.fn().mockRejectedValueOnce(new Error("stopped"));
  const show = (View: ReturnType<typeof lazyView>) =>
    act(async () => root.render(<Suspense fallback="on its way"><View /></Suspense>));
  const comeBack = () =>
    act(async () => void window.dispatchEvent(Object.assign(new Event("pageshow"), { persisted: true })));
  const sorry = /This page could not be fetched/;
  beforeEach(() => void (tab.reloading = false));

  it("is asked for again when it is opened", async () => {
    const fetchView = vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValue(() => "there");
    const View = lazyView(fetchView);
    await expect(View.load()).rejects.toThrow("offline");
    await show(View);
    expect(host.textContent).toBe("there");
    expect(loadNewVersion).not.toHaveBeenCalled();
  });

  it("is not missed by a reader who is on the way to another page", async () => {
    window.dispatchEvent(new Event("beforeunload"));
    await show(lazyView(stopped().mockResolvedValue(() => "there")));
    expect(host.textContent).toBe("on its way");
    await comeBack();
    expect(host.textContent).toBe("there");
    expect(loadNewVersion).not.toHaveBeenCalled();
  });

  it("has the page loaded anew when they are back and the browser does not ask twice, as Safari", async () => {
    window.dispatchEvent(new Event("beforeunload"));
    await show(lazyView(stopped().mockRejectedValue(new Error("Importing a module script failed"))));
    expect(loadNewVersion).not.toHaveBeenCalled(); // which would call them back
    await comeBack();
    expect(loadNewVersion).toHaveBeenCalledTimes(1);
  });

  it("went away with a deploy: the page is loaded anew, and says nothing until then", async () => {
    vi.mocked(loadNewVersion).mockImplementationOnce(() => void (tab.reloading = true));
    await show(lazyView(() => Promise.reject(new Error("no such file"))));
    expect(loadNewVersion).toHaveBeenCalledTimes(1);
    expect(host.textContent).toBe("");
  });

  it("leaves the rest of the page as it is, says so, and is tried again", async () => {
    const reload = vi.fn();
    vi.stubGlobal("location", { reload });
    const fetchView = vi.fn().mockRejectedValue(new Error("offline"));
    const View = lazyView(fetchView);
    await show(View);
    expect(host.querySelector("[role=alert]")!.textContent).toMatch(sorry);
    act(() => host.querySelector("button")!.click());
    expect(reload).toHaveBeenCalledTimes(1);
    window.dispatchEvent(new Event("online"));
    expect(reload).toHaveBeenCalledTimes(2);
    // its reader goes to another page, and points at the link to this one again
    act(() => root.render("another page"));
    window.dispatchEvent(new Event("online"));
    expect(reload).toHaveBeenCalledTimes(2);
    fetchView.mockResolvedValue(() => "there");
    await View.load();
    await show(View);
    expect(host.textContent).toBe("there");
    vi.unstubAllGlobals();
  });
});

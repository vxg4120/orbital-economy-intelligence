// @vitest-environment jsdom
import { act, Component, Suspense, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fetchAhead } from "../lib/fetchAhead";
import { lazyView } from "../lib/lazyView";
import { loadNewVersion } from "../lib/newVersion";
import { PAGES } from "../pages";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
vi.mock("../lib/newVersion", () => ({ loadNewVersion: vi.fn() }));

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
  const point = (html: string, kind: string) => {
    host.innerHTML = html;
    window.addEventListener(kind, fetchAhead);
    host.querySelector("b, a")!.dispatchEvent(new Event(kind, { bubbles: true }));
    window.removeEventListener(kind, fetchAhead);
  };

  it.each(["pointerover", "focusin"])("has the page's script fetched on %s", (kind) => {
    const [operator, buses] = [load("/operators/:operatorId"), load("/buses")];
    point('<a href="/operators/7?fleet_page=2"><b>SpaceX</b></a>', kind);
    expect(operator).toHaveBeenCalledTimes(1);
    expect(buses).not.toHaveBeenCalled();
  });

  it("does nothing when it leads elsewhere, and nothing else does anything either", () => {
    const loads = Object.keys(PAGES).map(load);
    point('<a href="https://example.org/operators">elsewhere</a>', "pointerover");
    point("<b>no link</b>", "pointerover");
    for (const l of loads) expect(l).not.toHaveBeenCalled();
  });

  it("keeps to itself that the script did not come", async () => {
    const failed = vi.spyOn(PAGES["/buses"].View, "load").mockRejectedValue(new Error("offline"));
    point('<a href="/buses">Buses</a>', "pointerover");
    await expect(failed.mock.results[0].value).rejects.toThrow("offline");
    expect(loadNewVersion).not.toHaveBeenCalled(); // and vitest fails on a rejection nobody takes
  });
});

describe("a view whose script does not come", () => {
  class Fault extends Component<{ children: ReactNode }> {
    state = { said: "" };
    static getDerivedStateFromError = (error: Error) => ({ said: error.message });
    render = () => this.state.said || this.props.children;
  }
  const show = (View: ReturnType<typeof lazyView>) =>
    act(async () => root.render(<Fault><Suspense fallback="on its way"><View /></Suspense></Fault>));

  it("is asked for again when it is opened", async () => {
    const fetchView = vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValue(() => "there");
    const View = lazyView(fetchView);
    await expect(View.load()).rejects.toThrow("offline");
    await show(View);
    expect(host.textContent).toBe("there");
    expect(loadNewVersion).not.toHaveBeenCalled();
  });

  it("went away with a deploy: the page is loaded anew", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    await show(lazyView(() => Promise.reject(new Error("no such file"))));
    expect(loadNewVersion).toHaveBeenCalledTimes(1);
    expect(host.textContent).toBe("no such file"); // main.tsx shows nothing while it is loaded anew
  });
});

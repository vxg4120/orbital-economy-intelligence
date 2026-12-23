// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import table from "../../public/seo-routes.json";
import App from "../App";
import { getAuditSummary, REQUEST_TIMEOUT_MS } from "../api/client";
import type { FirstPaint } from "../firstPaint";
import { lazyView } from "../lib/lazyView";
import { takeOver } from "../lib/takeOver";
import { PAGES } from "../pages";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const NAME = "{name}";

/** What the build writes down, made as the build makes it: where there is no window. */
let drawn: FirstPaint[];
/** The view of each page, and what is in the file that the page names. */
const views: Record<string, { view: unknown; file: object }> = {};
beforeAll(async () => {
  // the views of this app, before another one is made for the drawing
  for (const [path, { View, file }] of Object.entries(PAGES)) {
    const { default: view } = (await View.load()) as { default: unknown };
    views[path] = { view, file: await import(`../views/${file}.tsx`) };
  }
  vi.stubGlobal("window", undefined);
  vi.resetModules();
  // that a layout effect does nothing in a drawing, which is as it should be
  const said = vi.spyOn(console, "error").mockImplementation(() => {});
  const { firstPaints } = await import("../firstPaint");
  drawn = await firstPaints();
  for (const [text] of said.mock.calls) expect(text).toContain("useLayoutEffect does nothing on the server");
  said.mockRestore();
  vi.unstubAllGlobals();
}, 60_000);
const page = (path: string) => drawn.find((p) => p.path === path)!;

/** An address of each page. */
const PARTS: Record<string, string> = {
  satelliteId: "25544",
  operatorId: "7",
  caseId: "12",
  slug: "spx",
  night: "2026-12-12",
  kind: "manufacturer",
};
const fill = (text: string) => text.replace(/:(\w+)/g, (_, part: string) => PARTS[part]);
const at = (path: string) => (path === "*" ? "/nothing/here" : fill(path));

/** The page as it looks: a browser writes a style in its own way, and React puts a mark between the
    pieces of a sentence. The clock has no time before the app is there. */
function looks(html: string): string {
  const el = document.createElement("div");
  el.innerHTML = html.replace(/<!--.*?-->/g, "");
  for (const styled of el.querySelectorAll<HTMLElement>("[style]")) {
    const own = styled.style.cssText;
    styled.setAttribute("style", own);
  }
  return el.innerHTML.replace(/\d{4}-\d\d-\d\d \d\d:\d\d:\d\d/, "····-··-·· ··:··:··");
}

/** A request without an answer for as long as the test runs. The app shares one of them while it is
    under way (getStats), so it must not stay so for the next test. */
const never = () => new Promise<Response>((_, reject) => open.push(reject));
const open: ((why: Error) => void)[] = [];

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  vi.stubGlobal("scrollTo", () => {});
  vi.stubGlobal("fetch", never);
  Element.prototype.scrollIntoView = () => {}; // jsdom has none
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  vi.stubGlobal("fetch", () => Promise.reject(new Error("the test is over")));
  await act(async () => open.splice(0).forEach((end) => end(new Error("the test is over"))));
  host.remove();
  delete window.firstData;
  delete window.firstPress;
  delete globalThis.firstName;
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
const app = (address: string) => (
  <MemoryRouter initialEntries={[address]}>
    <App />
  </MemoryRouter>
);

describe("the pages", () => {
  it("are those of the server's route table", () => {
    // one entry of it is a list and one of its items: /operators/:operatorId?
    const both = table.routes.flatMap(({ pattern }) =>
      pattern.endsWith("?") ? [pattern.replace(/\/[^/]+$/, ""), pattern.slice(0, -1)] : [pattern],
    );
    expect(Object.keys(PAGES).sort()).toEqual(both.sort());
  });

  it.each(Object.keys(PAGES))("%s names the file that its view is in", (path) => {
    expect(Object.values(views[path].file)).toContain(views[path].view);
  });
});

describe("a view", () => {
  it("is there in the same moment once it has been loaded", async () => {
    const View = lazyView(async () => () => <p>there</p>);
    await View.load();
    act(() => root.render(<View />)); // with no fallback: one that waited would throw
    expect(host.textContent).toBe("there");
  });

  it("is loaded when it is opened, if nobody has done it before", async () => {
    const View = lazyView(async () => () => <p>there</p>);
    await act(async () => root.render(<View />));
    expect(host.textContent).toBe("there");
  });
});

describe("what the build draws", () => {
  it.each(Object.keys(PAGES))("is what the app shows first at %s", async (path) => {
    const { html } = page(path);
    await act(async () => root.render(app(at(path))));
    const shown = looks(host.innerHTML);
    // a name is in the drawing where the server knows one, and the app has not been told any here
    const gap = '<h1 class="$1" data-arriving="true"><span class="skeleton skeleton--name" aria-hidden="true"></span></h1>';
    const without = html
      .replace(/<h1 class="([^"]*)">\{name\}<\/h1>/, gap)
      .replace(NAME, path === "*" ? at(path) : "December 12, 2026");
    expect(shown).toBe(looks(without));
    expect(shown).not.toContain("Loading view");
  });

  it("has a place for the name exactly where the server has one to put there", () => {
    const named = drawn.filter((p) => p.html.includes(NAME));
    expect(named.map((p) => p.path)).toEqual([
      "/resolver/:satelliteId",
      "/operators/:operatorId",
      "/changes/:night",
      "*",
    ]);
    for (const p of named) expect(p.html.split(NAME)).toHaveLength(2);
  });

  it("tells nothing of the address it was drawn at", () => {
    for (const p of drawn) expect(p.html).not.toMatch(/2026|\/no\/such|\/buses\/x|resolver\/1"|review\/1"/);
  });

  it("brings a phone's strip of views to the open one, by itself", () => {
    const open = { offsetLeft: 600, offsetWidth: 100 };
    const strip = { scrollLeft: 0, clientWidth: 390, querySelector: () => open };
    // the text of it, run where nothing of the app is at hand
    new Function("document", page("/").settle)({ querySelector: () => strip });
    expect(strip.scrollLeft).toBe(600 - (390 - 100) / 2);
  });
});

describe("the name of what a page is about", () => {
  // the page's own address, so with an app that starts there
  it.each([
    ["/resolver/25544", "ISS (ZARYA)", ".idhead__name"],
    ["/operators/7", "SpaceX & <Co>", ".vhead__title"],
  ])("is what the server calls it, at %s", async (address, name, heading) => {
    window.history.replaceState(null, "", address);
    globalThis.firstName = name;
    vi.resetModules();
    const react = await import("react");
    const { createRoot } = await import("react-dom/client");
    const { BrowserRouter } = await import("react-router-dom");
    const { default: App } = await import("../App");
    const pages = await import("../pages");
    await pages.pageAt(address).View.load();
    const own = createRoot(host.appendChild(document.createElement("div")));
    react.act(() =>
      own.render(
        <BrowserRouter>
          <App />
        </BrowserRouter>,
      ),
    );
    expect(host.querySelector(heading)!.textContent).toBe(name);
    const escaped = name.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
    const { html } = page(address.replace("25544", ":satelliteId").replace("7", ":operatorId"));
    expect(looks(host.firstElementChild!.innerHTML)).toBe(looks(html.replace(NAME, escaped)));
    await react.act(async () => own.unmount());
    window.history.replaceState(null, "", "/");
  });
});

describe("what the page asks for ahead", () => {
  it.each(Object.keys(PAGES))("is what %s asks for itself", async (path) => {
    const fetched: string[] = [];
    vi.stubGlobal("fetch", (url: string) => {
      fetched.push(url);
      return never();
    });
    const ahead = page(path).asks.map(fill);
    window.firstData = Object.fromEntries(ahead.map((url) => [url, never()]));
    const query = path === "/buses/:slug" ? "?kind=manufacturer" : "";
    await act(async () => root.render(app(at(path) + query)));
    expect(Object.keys(window.firstData)).toEqual([]); // every answer has been taken
    expect(fetched.filter((url) => ahead.includes(url))).toEqual([]);
  });
});

describe("an answer that the page has asked for ahead", () => {
  const URL = "/api/audit/summary";
  let fetched: number;
  beforeEach(() => {
    fetched = 0;
    vi.stubGlobal("fetch", async () => {
      fetched++;
      return Response.json("asked again");
    });
  });
  const ask = getAuditSummary as unknown as () => Promise<string>;

  it("is taken once", async () => {
    window.firstData = { [URL]: Promise.resolve(Response.json("ahead")) };
    expect(await ask()).toBe("ahead");
    expect(fetched).toBe(0);
    expect(await ask()).toBe("asked again");
  });

  it("counts as never sent when it was lost on the way", async () => {
    const lost = Promise.reject(new TypeError("Failed to fetch"));
    lost.catch(() => {});
    window.firstData = { [URL]: lost };
    expect(await ask()).toBe("asked again");
    expect(fetched).toBe(1);
  });

  it("tells an error as any other", async () => {
    window.firstData = {
      [URL]: Promise.resolve(Response.json({ detail: "not computed yet" }, { status: 503 })),
    };
    await expect(ask()).rejects.toThrow("503 not computed yet for /audit/summary");
    expect(fetched).toBe(0);
  });

  it("is too old after a minute", async () => {
    window.firstData = { [URL]: Promise.resolve(Response.json("ahead")) };
    vi.spyOn(performance, "now").mockReturnValue(60_001);
    expect(await ask()).toBe("asked again");
  });

  it.each([
    ["does not come", () => never()],
    ["does not end", async () => ({ ok: true, json: () => never() }) as unknown as Response],
  ])("is not waited for longer than one of the page's own when it %s", async (_how, sent) => {
    vi.useFakeTimers();
    window.firstData = { [URL]: sent() };
    const asked = ask().catch((e: Error) => e.message);
    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS);
    expect(await asked).toBe("No answer from the API within 30s for /audit/summary");
  });
});

describe("when the app takes the place of the drawing", () => {
  const field = () => host.querySelector<HTMLInputElement>('input[type="search"]')!;
  const start = (address: string) => {
    host.innerHTML = page(address).html;
    host.dataset.drawn = "page";
  };
  const over = (address: string) =>
    act(async () => takeOver(host, () => root.render(app(address))));

  it("shows the same, and the view does not fade in once more", async () => {
    start("/operators");
    const before = looks(host.innerHTML);
    await over("/operators");
    const view = host.querySelector<HTMLElement>(".fadein")!;
    expect(view.style.animation).toBe("none");
    view.removeAttribute("style");
    expect(looks(host.innerHTML)).toBe(before);
    expect(host.dataset.drawn).toBeUndefined();
  });

  it("keeps what has been typed, and the search follows it", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const asked: string[] = [];
    vi.stubGlobal("fetch", (url: string) => {
      asked.push(url);
      return never();
    });
    start("/operators");
    field().focus();
    field().value = "space";
    field().setSelectionRange(2, 4);
    await over("/operators");
    expect(field().value).toBe("space");
    expect(document.activeElement).toBe(field());
    expect([field().selectionStart, field().selectionEnd]).toEqual([2, 4]);
    await act(() => vi.advanceTimersByTimeAsync(1_000));
    expect(asked.filter((url) => url.includes("q=space"))).toHaveLength(1);
  });

  it("keeps the keyboard's place", async () => {
    start("/conflicts");
    host.querySelector<HTMLAnchorElement>('.rail a[href="/reentries"]')!.focus();
    await over("/conflicts");
    expect(document.activeElement).toBe(host.querySelector('.rail a[href="/reentries"]'));
  });

  it("keeps a strip where it was moved to", async () => {
    // jsdom lays nothing out, but remembers the number
    start("/conflicts");
    host.querySelector(".rail")!.scrollLeft = 480;
    await over("/conflicts");
    expect(host.querySelector(".rail")!.scrollLeft).toBe(480);
  });

  it("does what the last button would have done that was pressed", async () => {
    start("/conflicts");
    const tabs = () => [...host.querySelectorAll<HTMLButtonElement>(".tab")];
    const [, decay, stale] = tabs();
    window.firstPress = stale;
    window.firstPress = decay;
    await over("/conflicts");
    expect(tabs().map((tab) => tab.getAttribute("aria-pressed"))).toEqual(["false", "true", "false"]);
    expect(host.onclick).toBeNull();
  });

  it("does not follow a link again that the browser follows itself", async () => {
    start("/conflicts");
    window.firstPress = host.querySelector('.rail a[href="/reentries"]');
    await over("/conflicts");
    expect(host.querySelector("h1")!.textContent).toBe("Conflicts");
  });

  it("takes the focus from nobody who had none", async () => {
    start("/operators");
    await over("/operators");
    expect(document.activeElement).toBe(document.body);
    expect(field().value).toBe("");
  });

  it("works without a drawing as well", async () => {
    await over("/operators");
    expect(host.querySelector("h1")!.textContent).toBe("Operators");
  });
});

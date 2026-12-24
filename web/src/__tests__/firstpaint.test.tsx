// @vitest-environment jsdom
import { act, Suspense } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import table from "../../public/seo-routes.json";
import App from "../App";
import { getAuditSummary, getStats, REQUEST_TIMEOUT_MS } from "../api/client";
import stats from "../api/fixtures/stats.json";
import type { FirstPaint } from "../firstPaint";
import { fmtInt } from "../lib/format";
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
};
const fill = (text: string) => text.replace(/:(\w+)/g, (_, part: string) => PARTS[part]);
const at = (path: string) => (path === "*" ? "/nothing/here" : fill(path));

/** The page as it looks. A browser writes a style in its own way. Where two pieces of a sentence meet
    there is a comment in the drawing, and in the app nothing that its HTML would show: a mark says so
    of both, for a line can break differently at such a place. The clock has no time before the app is
    there. */
function looks(page: string | Element): string {
  const el = document.createElement("div");
  if (typeof page === "string") el.innerHTML = page;
  else el.append(...page.cloneNode(true).childNodes);
  const pieces = document.createTreeWalker(el, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_COMMENT);
  const found: CharacterData[] = [];
  while (pieces.nextNode()) found.push(pieces.currentNode as CharacterData);
  for (const piece of found) {
    if (piece instanceof Comment || !piece.data) piece.remove();
    else if (piece.previousSibling instanceof Text) piece.before("¦");
  }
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
    await act(async () => root.render(<Suspense fallback="not yet" children={<View />} />));
    expect(host.textContent).toBe("there");
  });
});

describe("what the build draws", () => {
  it.each(Object.keys(PAGES))("is what the app shows first at %s", async (path) => {
    const { html } = page(path);
    await act(async () => root.render(app(at(path))));
    const shown = looks(host);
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
      "/buses/:slug",
      "/changes/:night",
      "*",
    ]);
    for (const p of named) expect(p.html.split(NAME)).toHaveLength(2);
  });

  it("tells nothing of the address it was drawn at", () => {
    for (const p of drawn) expect(p.html).not.toMatch(/2026|\/no\/such|\/buses\/x|resolver\/1"|review\/1"/);
  });

  it("gives no time, for it would be that of the build", () => {
    for (const p of drawn) expect(p.html).toContain(">····-··-·· ··:··:··<");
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
    ["/buses/spx", "SpaceX", ".vhead__title"],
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
    const { html } = page(address.replace("25544", ":satelliteId").replace("7", ":operatorId").replace("spx", ":slug"));
    expect(looks(host.firstElementChild!)).toBe(looks(html.replace(NAME, escaped)));
    await react.act(async () => own.unmount());
    window.history.replaceState(null, "", "/");
  });

  it("is that of the address that was opened, and of no other", async () => {
    window.history.replaceState(null, "", "/buses/iceye/?kind=bus&sort=name");
    globalThis.firstName = "ICEYE bus";
    vi.resetModules();
    const react = await import("react");
    const { createRoot } = await import("react-dom/client");
    const { MemoryRouter: Router } = await import("react-router-dom");
    const { Name } = await import("../components/Name");
    const said = (address: string) => {
      const own = createRoot(host.appendChild(document.createElement("div")));
      react.act(() =>
        own.render(
          <Router initialEntries={[address]}>
            <Name />
          </Router>,
        ),
      );
      const text = host.lastElementChild!.textContent;
      react.act(() => own.unmount());
      return text;
    };
    expect(said("/buses/iceye?kind=bus")).toBe("ICEYE bus");
    expect(said("/buses/iceye?page=2&kind=bus")).toBe("ICEYE bus");
    // the company of the same slug, and the plain address, which opens it
    expect(said("/buses/iceye?kind=manufacturer")).toBe("");
    expect(said("/buses/iceye")).toBe("");
    expect(said("/buses/umbra?kind=bus")).toBe("");
    window.history.replaceState(null, "", "/");
  });
});

describe("what the page asks for ahead", () => {
  /** What a page asks for besides. It stands further down, and is not to share the line with what the
      reader sees first. */
  const fleets = "/api/operators?limit=100&offset=0&sort=fleet";
  const makers = "/api/buses?group=manufacturer&sort=fleet&min_n=5&limit=50&offset=0&dir=desc";
  const later: Record<string, string[]> = {
    "/": [
      "/api/audit/summary",
      "/api/congestion",
      "/api/environment?days=60",
      "/api/reentries/upcoming",
      "/api/changes",
    ],
    "/operators": ["/api/congestion"],
    "/operators/:operatorId": [fleets, "/api/congestion"],
    "/review/:caseId": ["/api/review/cases?only=unlabeled&limit=500&offset=0"],
    "/buses": ["/api/buses/methodology"],
    "/buses/:slug": [makers, "/api/buses/methodology"],
    "/filings": ["/api/filings/methodology"],
  };

  it.each([...Object.keys(PAGES).map((path) => [path, ""]), ["/buses/:slug", "?kind=bus"]])(
    "is what %s%s asks for first",
    async (path, query) => {
      const fetched: string[] = [];
      vi.stubGlobal("fetch", (url: string) => {
        fetched.push(url);
        return never();
      });
      // the address's own parameters go along, where it has them (api/first_paint.py, _urls)
      const ahead = page(path).asks.map((ask) => fill(ask.replace("?kind=:kind", query)));
      window.firstData = Object.fromEntries(ahead.map((url) => [url, never()]));
      await act(async () => root.render(app(at(path) + query)));
      expect(Object.keys(window.firstData)).toEqual([]); // every answer has been taken
      expect(fetched).toEqual((later[path] ?? []).map((url) => (query ? url.replace("manufacturer", "bus") : url)));
    },
  );
});

describe("the frame around every page", () => {
  it("leads to the pages that there are, and marks the open one", async () => {
    await act(async () => root.render(app("/reentries")));
    const links = [...host.querySelectorAll(".rail a")];
    // every page that is not about one thing
    expect(links.map((a) => a.getAttribute("href")).sort()).toEqual(
      Object.keys(PAGES).filter((path) => !/[:*]/.test(path)).sort(),
    );
    const open = links.filter((a) => a.matches(".is-active"));
    expect(open.map((a) => a.getAttribute("href"))).toEqual(["/reentries"]);
  });

  it("shows each figure under its own name", async () => {
    vi.stubGlobal("fetch", (url: string) => (url === "/api/stats" ? Promise.resolve(Response.json(stats)) : never()));
    await act(async () => root.render(app("/filings")));
    const { satellites, operators, gp_elements, conflicts, coverage } = stats;
    const tiles = Object.fromEntries(
      [...host.querySelectorAll(".tele")].map((tile) => {
        const figure = tile.querySelector(".tele__v")!;
        return [tile.querySelector(".tele__k")!.textContent, [figure.textContent, figure.getAttribute("title")]];
      }),
    );
    // in full in the title, unless that says something else
    const exact = (name: string) => tiles[name][1] ?? tiles[name][0];
    expect(exact("objects")).toBe(fmtInt(satellites));
    expect(exact("operators")).toBe(fmtInt(operators));
    expect(exact("element sets")).toBe(fmtInt(gp_elements));
    expect(tiles["owner known"][0]).toBe(`${coverage.operator_pct}%`);
    expect(exact("conflicts")).toBe(fmtInt(conflicts.status + conflicts.decay + conflicts.stale_owners));
  });

  it("has a clock that goes", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "Date"], now: new Date("2026-12-23T20:17:58Z") });
    await act(async () => root.render(app("/filings")));
    const clock = () => host.querySelector(".topbar__clock .tele__v")!.textContent;
    expect(clock()).toBe("2026-12-23 20:17:58");
    await act(async () => vi.advanceTimersByTime(3_000));
    expect(clock()).toBe("2026-12-23 20:18:01");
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

  it("is of no use any more once one of them was an error", async () => {
    // where a list is asked for after its numbers, a Retry of those would come upon the error of before
    window.firstData = {
      "/api/stats": Promise.resolve(new Response("down", { status: 502 })),
      [URL]: Promise.resolve(new Response("down", { status: 502 })),
    };
    await expect(getStats()).rejects.toThrow("502");
    expect(await ask()).toBe("asked again");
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
    const before = looks(host);
    await over("/operators");
    const view = host.querySelector<HTMLElement>(".fadein")!;
    expect(view.style.animation).toBe("none");
    view.removeAttribute("style");
    expect(looks(host)).toBe(before);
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

  it("keeps a tick and what was folded out, and clicks nothing else", () => {
    let clicks = 0;
    const fields = (
      <>
        <input type="checkbox" onChange={() => clicks++} />
        <input type="checkbox" defaultChecked onChange={() => clicks++} />
        <details><summary>more</summary></details>
      </>
    );
    host.innerHTML = '<input type="checkbox"><input type="checkbox" checked=""><details><summary>more</summary></details>';
    host.querySelector("input")!.checked = true;
    host.querySelector("details")!.open = true;
    act(() => takeOver(host, () => root.render(fields)));
    expect([...host.querySelectorAll("input")].map((box) => box.checked)).toEqual([true, true]);
    expect(host.querySelector("details")!.open).toBe(true);
    expect(clicks).toBe(1);
  });

  it("does not follow a link again that the browser follows itself", async () => {
    start("/conflicts");
    window.firstPress = host.querySelector('.rail a[href="/reentries"]');
    await over("/conflicts");
    expect(host.querySelector("h1")!.textContent).toBe("Conflicts");
  });

  it("does nothing where the app shows something else", async () => {
    host.innerHTML = '<div><input type="search"><button>More</button></div>';
    const field = host.querySelector("input")!;
    field.value = "typed";
    field.focus();
    window.firstPress = host.querySelector("button");
    const followed = vi.fn();
    const view = <div><p>no field</p><a onClick={followed}>another page</a></div>;
    await act(async () => takeOver(host, () => root.render(view)));
    expect(host.innerHTML).toBe("<div><p>no field</p><a>another page</a></div>");
    expect(document.activeElement).toBe(document.body);
    expect(followed).not.toHaveBeenCalled();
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

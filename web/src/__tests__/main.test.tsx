// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import shell from "../../index.html?raw";

/* main.tsx starts the app when it is imported, so each test imports it anew. */
const app = vi.hoisted(() => ({
  view: () => "the app" as string,
  load: async (): Promise<unknown> => undefined,
  ahead: 0,
}));
vi.mock("../App", () => ({ default: () => <p>{app.view()}<input /></p> }));
vi.mock("../pages", () => ({ pageAt: () => ({ View: { load: () => app.load() } }) }));
vi.mock("../lib/fetchAhead", () => ({ fetchAhead: () => app.ahead++ }));

let host: HTMLElement;
let listening: [string, EventListener, AddEventListenerOptions][];
const start = async (drawn = true) => {
  if (drawn) host.dataset.drawn = "page";
  vi.resetModules();
  await import("../main");
  await turn();
};
const turn = (ms = 0) => new Promise((resolve) => setTimeout(resolve, ms));
/** What jsdom does not know: that the pointer is down on something, until the function is called. */
const press = () => {
  let pressed: Element | null = host.querySelector("p");
  const find = host.querySelector.bind(host);
  vi.spyOn(host, "querySelector").mockImplementation((what: string) => (what === ":active" ? pressed : find(what)));
  return () => void (pressed = null);
};
/** React renders in its own time where nobody waits for it. */
const shows = (text: string) => vi.waitFor(() => expect(host.textContent).toBe(text));

beforeEach(() => {
  document.body.innerHTML = '<div id="root"><p>the drawing<input></p></div>';
  host = document.getElementById("root")!;
  window.firstDrawn = [...host.querySelectorAll<HTMLElement>("*")].map((el) => [el, 0]);
  vi.stubGlobal("scrollTo", () => {});
  const listen = window.addEventListener.bind(window);
  listening = [];
  vi.spyOn(window, "addEventListener").mockImplementation((type: string, listener: unknown, options?: unknown) => {
    listening.push([type, listener as EventListener, options as AddEventListenerOptions]);
    listen(type, listener as EventListener, options as AddEventListenerOptions);
  });
  Object.assign(app, { view: () => "the app", load: async () => undefined, ahead: 0 });
});
afterEach(() => {
  for (const listener of listening) window.removeEventListener(...listener);
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("the start of the app", () => {
  it("waits for the script of the page's view, and takes over what was typed until then", async () => {
    let there = () => {};
    app.load = () => new Promise<void>((resolve) => (there = resolve));
    window.firstText = document.createElement("div");
    await start();
    expect(host.textContent).toBe("the drawing");
    // from here on index.html does not say that the page did not load completely
    expect(window.firstText).toBeUndefined();
    host.querySelector("input")!.value = "typed";
    window.firstPress = document.createElement("button");
    there();
    await shows("the app");
    expect(host.querySelector("input")!.value).toBe("typed");
    // nothing of the drawing is held on to
    expect([window.firstDrawn, window.firstPress]).toEqual([undefined, undefined]);
  });

  it("does not wait for a script that does not come: the app says so then", async () => {
    app.load = () => Promise.reject(new Error("no such file"));
    await start();
    await shows("the app");
  });

  it("does not wait at all where there is no drawing", async () => {
    app.load = () => new Promise(() => {});
    await start(false);
    await shows("the app");
  });

  it("waits until a press has ended, for the click belongs to what was pressed", async () => {
    const release = press();
    await start();
    await turn(120);
    expect(host.textContent).toBe("the drawing");
    release();
    await shows("the app");
  });

  /** The start with a clock that the test moves on. */
  const startOnClock = async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "performance"] });
    host.dataset.drawn = "page";
    vi.resetModules();
    await import("../main");
    await vi.advanceTimersByTimeAsync(0);
  };

  it("waits for a pause while a number is typed: no script gets to see a \".\" at its end", async () => {
    const field = host.querySelector("input")!;
    field.type = "number";
    field.focus();
    await startOnClock();
    for (let key = 0; key < 5; key++) {
      await vi.advanceTimersByTimeAsync(600);
      field.dispatchEvent(new Event("input", { bubbles: true }));
    }
    await vi.advanceTimersByTimeAsync(600);
    expect(host.textContent).toBe("the drawing");
    await vi.advanceTimersByTimeAsync(200);
    expect(host.textContent).toBe("the app");
  });

  it.each([
    ["goes on", 800],
    ["does not go on", 10_100],
  ])("waits longer for a number that has only begun, with a \"-\", until its reader %s", async (how, then) => {
    const field = host.querySelector("input")!;
    field.type = "number";
    field.focus();
    // jsdom does not know of it
    const validity = vi.spyOn(field, "validity", "get").mockReturnValue({ badInput: true } as ValidityState);
    await startOnClock();
    await vi.advanceTimersByTimeAsync(9_900);
    if (how === "goes on") validity.mockReturnValue({ badInput: false } as ValidityState);
    field.dispatchEvent(new Event("input", { bubbles: true })); // "-3", or "-."
    await vi.advanceTimersByTimeAsync(then - 200);
    expect(host.textContent).toBe("the drawing");
    await vi.advanceTimersByTimeAsync(200);
    expect(host.textContent).toBe("the app");
  });

  it("waits for nobody else", async () => {
    const field = host.querySelector("input")!;
    field.after(Object.assign(document.createElement("input"), { type: "number" }));
    field.focus();
    await startOnClock();
    expect(host.textContent).toBe("the app");
  });

  it("does not wait for ever for the end of a press", async () => {
    press();
    await startOnClock();
    await vi.advanceTimersByTimeAsync(1_900);
    expect(host.textContent).toBe("the drawing");
    await vi.advanceTimersByTimeAsync(200);
    vi.useRealTimers();
    await shows("the app");
  });

  it("fetches ahead what a pointer or the keyboard comes to", async () => {
    await start();
    await shows("the app");
    for (const event of ["pointerover", "focusin"]) host.dispatchEvent(new Event(event, { bubbles: true }));
    expect(app.ahead).toBe(2);
  });

  it("does not let a double click press what has come under the pointer", async () => {
    await start();
    await shows("the app");
    const click = (detail: number) => {
      const link = document.body.appendChild(document.createElement("a"));
      link.onclick = (e) => e.stopPropagation(); // the window hears of it on the way down
      return link.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, detail }));
    };
    expect([click(1), click(2)]).toEqual([true, false]);
  });
});

describe("a fault that nothing in the app has caught", () => {
  it("is shown in place of an empty page, with a way out", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    app.view = () => {
      throw new Error("x is not a function");
    };
    await start();
    await vi.waitFor(() => expect(host.querySelector("[role=alert]")!.textContent).toContain("x is not a function"));
    expect(host.querySelector("button")!.textContent).toContain("Reload");
  });
});

/** The scripts of index.html itself, which run before the app and without it. */
describe("a page whose app does not come", () => {
  const [code] = /if \(window\.matchMedia[^]*?(?=<\/script>)/.exec(shell)!;
  const reload = vi.fn();
  const text = () => document.querySelector(".prerender")!;
  const lost = (what: string, src = "/assets/index-A1b2.js") => {
    const el = document.createElement(what);
    if (what === "script") (el as HTMLScriptElement).type = "module";
    el.setAttribute("src", src);
    document.head.append(el);
    el.dispatchEvent(new Event("error"));
    el.remove();
  };
  /** As the server sends it: the text, and the drawing in its place. */
  const open = (state: DocumentReadyState = "interactive") => {
    document.documentElement.className = "";
    document.body.innerHTML = '<div id="root" data-drawn="page"><p>Loading</p></div>';
    window.firstText = Object.assign(document.createElement("div"), { className: "prerender", innerHTML: "<h1>Operators</h1>" });
    vi.spyOn(document, "readyState", "get").mockReturnValue(state);
    new Function("location", code)({ reload });
  };
  beforeEach(() => {
    vi.spyOn(Date, "now").mockReturnValue(1_800_000_000_000);
    sessionStorage.clear();
    reload.mockClear();
  });
  afterEach(() => delete window.firstText);

  it("is loaded anew, once a minute at most, and shows its text after that", () => {
    open();
    lost("script");
    expect(reload).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).toBe("Loading");
    lost("script");
    expect(reload).toHaveBeenCalledTimes(1);
    expect(text().textContent).toBe("This page did not load completely. Load it again" + "Operators");
    expect(text().querySelector("a")!.href).toBe(window.location.href);
    // which index.html hides where the app will run
    expect(document.documentElement.className).toBe("");
    expect(document.getElementById("root")!.dataset.drawn).toBeUndefined();
    vi.mocked(Date.now).mockReturnValue(1_800_000_060_000);
    lost("script");
    expect(reload).toHaveBeenCalledTimes(2);
  });

  it("shares that minute with the app, which does the same for the script of a view", async () => {
    const { loadNewVersion } = await vi.importActual<typeof import("../lib/newVersion")>("../lib/newVersion");
    const again = vi.fn();
    open();
    loadNewVersion(again);
    lost("script");
    expect(again).toHaveBeenCalledTimes(1);
    expect(reload).not.toHaveBeenCalled();
    sessionStorage.clear();
    lost("script");
    loadNewVersion(again);
    expect(again).toHaveBeenCalledTimes(1);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["is offline", () => void vi.spyOn(navigator, "onLine", "get").mockReturnValue(false)],
    ["cannot remember that it tried", () =>
      void vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); })],
    ["forgets it at once", () => void vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {})],
  ])("shows its text at once in a tab that %s", (_what, so) => {
    so();
    open();
    lost("script");
    expect(reload).not.toHaveBeenCalled();
    expect(text().textContent).toContain("Operators");
  });

  it("calls nobody back who is on the way to another page, where Firefox stops the script", () => {
    vi.useFakeTimers();
    open();
    window.dispatchEvent(new Event("beforeunload"));
    lost("script");
    vi.advanceTimersByTime(9_999);
    expect(document.body.textContent).toBe("Loading");
    vi.advanceTimersByTime(1); // still here: the link was a file, or they pressed Stop
    expect(text().textContent).toContain("Operators");
    expect(reload).not.toHaveBeenCalled();
    vi.useRealTimers();
  });

  it("says so in the other browsers too, which drop the script without a word", () => {
    vi.useFakeTimers();
    open();
    window.dispatchEvent(new Event("beforeunload"));
    vi.advanceTimersByTime(9_999);
    expect(document.body.textContent).toBe("Loading");
    vi.advanceTimersByTime(1);
    expect(text().textContent).toContain("This page did not load completely.");
    expect(reload).not.toHaveBeenCalled();
    window.dispatchEvent(new Event("beforeunload")); // "Load it again", on a slow line
    vi.advanceTimersByTime(10_000);
    expect(document.querySelectorAll("[role=alert]")).toHaveLength(1);
    open();
    window.dispatchEvent(new Event("beforeunload"));
    delete window.firstText; // the app has begun, and fetches its view again (main.tsx, lib/leaving.ts)
    vi.advanceTimersByTime(10_000);
    expect(document.body.textContent).toBe("Loading");
    vi.useRealTimers();
  });

  it("is loaded anew for a reader who comes back to it: Safari does not go on with what it has stopped", () => {
    const shown = (persisted: boolean) =>
      window.dispatchEvent(Object.assign(new Event("pageshow"), { persisted }));
    open();
    shown(false);
    expect(reload).not.toHaveBeenCalled();
    shown(true);
    shown(true); // each time, for nobody comes back without having left
    expect(reload).toHaveBeenCalledTimes(2);
    delete document.getElementById("root")!.dataset.drawn; // the app is there
    shown(true);
    expect(reload).toHaveBeenCalledTimes(2);
  });

  it("waits for the text when the script was lost before that was there", () => {
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    open("loading");
    lost("script");
    expect(document.querySelector(".prerender")).toBeNull();
    window.dispatchEvent(new Event("DOMContentLoaded"));
    expect(text().textContent).toContain("Operators");
  });

  it("is not one that lacks a picture, a style sheet or the script of an extension", () => {
    open();
    lost("img");
    lost("link");
    lost("script", "chrome-extension://abc/assets/index.js");
    window.dispatchEvent(new ErrorEvent("error", { message: "a fault in some script" }));
    expect(reload).not.toHaveBeenCalled();
    expect(document.body.textContent).toBe("Loading");
  });

  it("takes the reader's own colors for its buttons too, which Firefox does only for a light and dark page", () => {
    const tag = Object.assign(document.createElement("meta"), { name: "color-scheme", content: "dark" });
    document.head.append(tag);
    const scheme = (own: boolean) => {
      vi.stubGlobal("matchMedia", (what: string) => ({ matches: own && what === "(forced-colors: active)" }));
      open();
      vi.unstubAllGlobals();
      return tag.content;
    };
    expect(scheme(false)).toBe("dark");
    expect(scheme(true)).toBe("light dark");
    tag.remove();
  });

  it("is hidden from no browser that is too old for the app", () => {
    const says = (syntax: unknown) => {
      document.documentElement.className = "";
      new Function("Function", code)(syntax);
      return document.documentElement.className;
    };
    expect(says(Function)).toBe("js");
    expect(says(() => { throw new SyntaxError("Unexpected token '.'"); })).toBe("");
  });
});

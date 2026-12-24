// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { leaveSearchOnEnter, reachScrollers } from "../lib/keyboard";
import main from "../main.tsx?raw";

/** The key comes up after the field's own handlers and after the form was sent, so nothing is lost. */
describe("the Search key of a phone's keyboard", () => {
  const touch = (yes: boolean) =>
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: yes && q === "(pointer: coarse)" }));
  const field = (type: string) => {
    const input = document.createElement("input");
    input.type = type;
    document.body.append(input);
    input.focus();
    expect(document.activeElement).toBe(input);
    return input;
  };
  const press = (on: Element, init: KeyboardEventInit) =>
    on.dispatchEvent(new KeyboardEvent("keyup", { bubbles: true, ...init }));

  beforeEach(() => window.addEventListener("keyup", leaveSearchOnEnter));
  afterEach(() => {
    window.removeEventListener("keyup", leaveSearchOnEnter);
    document.body.replaceChildren();
    vi.unstubAllGlobals();
  });

  it("puts the keyboard away, so that the results can be seen", () => {
    touch(true);
    press(field("search"), { key: "Enter" });
    expect(document.activeElement).toBe(document.body);
  });
  it("keeps the focus beside a real keyboard, and where nothing can tell", () => {
    touch(false);
    const input = field("search");
    press(input, { key: "Enter" });
    expect(document.activeElement).toBe(input);
    vi.unstubAllGlobals();
    press(input, { key: "Enter" });
    expect(document.activeElement).toBe(input);
  });
  it("leaves other keys, other fields and a word that is still being composed alone", () => {
    touch(true);
    const search = field("search");
    press(search, { key: "k" });
    press(search, { key: "Enter", isComposing: true });
    expect(document.activeElement).toBe(search);
    const place = field("number");
    press(place, { key: "Enter" });
    expect(document.activeElement).toBe(place);
  });
  it("is listened for on every page", () => {
    expect(main).toContain('window.addEventListener("keyup", leaveSearchOnEnter);');
  });
});

/** Safari's Tab key passes over a box that scrolls; the browsers that stop there are not disturbed. */
describe("a strip or a table that is wider than the screen", () => {
  const box = (html: string, wide: number) => {
    const el = document.createElement("div");
    el.className = "table-wrap";
    el.innerHTML = html;
    Object.defineProperty(el, "clientWidth", { value: 300 });
    Object.defineProperty(el, "scrollWidth", { value: wide, writable: true });
    document.body.append(el);
    return el;
  };
  const press = (key: string) =>
    document.body.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));

  beforeEach(() => window.addEventListener("keydown", reachScrollers, true));
  afterEach(() => {
    window.removeEventListener("keydown", reachScrollers, true);
    document.body.replaceChildren();
  });

  it("is a stop of the Tab key while it scrolls and holds nothing that takes the focus", () => {
    const table = box("<table></table>", 500);
    press("k");
    expect(table.getAttribute("tabindex")).toBeNull();
    press("Tab");
    expect(table.getAttribute("tabindex")).toBe("0");
    Object.assign(table, { scrollWidth: 300 });
    press("Tab");
    expect(table.getAttribute("tabindex")).toBeNull();
  });
  it("is none where a row, a link or a button in it is one", () => {
    const boxes = ["<p tabindex='0'>", "<a href='/x'>x</a>", "<button>x</button>"].map((h) => box(h, 500));
    const link = box("<a href='/x' tabindex='-1'>x</a>", 500);
    press("Tab");
    for (const b of boxes) expect(b.getAttribute("tabindex")).toBeNull();
    expect(link.getAttribute("tabindex")).toBe("0");
  });
  it("is asked for on every page", () => {
    expect(main).toContain('window.addEventListener("keydown", reachScrollers, true);');
  });
});

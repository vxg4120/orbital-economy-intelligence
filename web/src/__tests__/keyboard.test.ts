// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { leaveSearchOnEnter } from "../lib/keyboard";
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

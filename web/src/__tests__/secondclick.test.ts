// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ignoreSecondClick } from "../lib/secondClick";

/* What counts is the click's `detail`: how many times in a row the pointer was pressed at that spot,
   whatever is there by now. A click of the keyboard, or of a script, has 0. */

let pressed: string[];
const press = (id: string, detail: number) => {
  const click = new MouseEvent("click", { bubbles: true, cancelable: true, detail });
  document.getElementById(id)!.dispatchEvent(click);
  return !click.defaultPrevented;
};

beforeEach(() => {
  pressed = [];
  document.body.innerHTML = `<main>
    <a href="#1"><b id="first">SPUTNIK 1</b></a><a href="#2"><b id="second">SPUTNIK 2</b></a>
    <button id="next">Next</button><table><tr><td id="cell">1957</td></tr></table>
    <label id="label"><input type="checkbox" id="box">Active only</label><p id="text">Two of them.</p></main>`;
  document.querySelector("main")!.addEventListener("click", (e) => pressed.push((e.target as Element).id));
  window.addEventListener("click", ignoreSecondClick, true);
});
afterEach(() => window.removeEventListener("click", ignoreSecondClick, true));

describe("the second half of a double click", () => {
  it.each(["second", "next", "cell"])("does nothing to what has come under the pointer: %s", (other) => {
    expect(press("first", 1)).toBe(true);
    expect(press(other, 2)).toBe(false);
    expect(press(other, 3)).toBe(false);
    expect(pressed).toEqual(["first"]);
  });

  it("does nothing either where the first was on no link or button", () => {
    press("text", 1);
    expect(press("second", 2)).toBe(false);
    expect(pressed).toEqual(["text"]);
  });

  it("counts where the first was", () => {
    expect([press("next", 1), press("next", 2), press("next", 3)]).toEqual([true, true, true]);
    expect(pressed).toEqual(["next", "next", "next"]);
  });

  it("goes on to a box and to a text, which open nothing", () => {
    press("first", 1);
    expect([press("text", 2), press("label", 2)]).toEqual([true, true]);
    expect(document.querySelector<HTMLInputElement>("#box")!.checked).toBe(true);
  });
});

it("leaves two clicks alone, and the keyboard", () => {
  expect([press("first", 1), press("second", 1), press("next", 0), press("cell", 0)]).toEqual([true, true, true, true]);
  expect(pressed).toEqual(["first", "second", "next", "cell"]);
});

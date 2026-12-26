// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, useNavigate, type NavigateFunction } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let go: NavigateFunction;
const Stand = () => {
  go = useNavigate();
  return <h1>a view</h1>;
};
vi.mock("../views/Overview", () => ({ Overview: () => <Stand /> }));
vi.mock("../views/Conflicts", () => ({ Conflicts: () => <Stand /> }));
vi.mock("../views/Reentries", () => ({ Reentries: () => <Stand /> }));
vi.mock("../views/NotFound", () => ({ NotFound: () => <Stand /> }));

/* jsdom has no layout: every link of the rail is 90px wide, one beside the other, on a phone of 390. */
const box = (of: (el: HTMLElement) => number) => ({ configurable: true, get: function (this: HTMLElement) { return of(this); } });
const sizes = {
  offsetLeft: box((el) => [...(el.parentElement?.children ?? [])].indexOf(el) * 90),
  offsetWidth: box(() => 90),
  clientWidth: box(() => 390),
};
const plain = Object.fromEntries(
  Object.keys(sizes).map((k) => [k, Object.getOwnPropertyDescriptor(HTMLElement.prototype, k)]),
);

let host: HTMLDivElement;
let root: Root;
const strip = () => host.querySelector<HTMLElement>(".rail")!;
beforeEach(async () => {
  Object.defineProperties(HTMLElement.prototype, sizes);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => root.render(<MemoryRouter initialEntries={["/reentries"]}><App /></MemoryRouter>));
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  for (const [k, was] of Object.entries(plain)) {
    if (was) Object.defineProperty(HTMLElement.prototype, k, was);
    else delete (HTMLElement.prototype as unknown as Record<string, unknown>)[k];
  }
});

/** With eleven views the strip is more than twice as wide as a phone, and the last ones start far
    past its edge. */
describe("the rail as a strip", () => {
  it("shows the link of the page that is open, in the middle of the screen", async () => {
    expect(strip().querySelector(".is-active")!.textContent).toContain("Reentries");
    expect(strip().scrollLeft).toBe(9 * 90 - 150);
    await act(async () => go("/conflicts"));
    expect(strip().scrollLeft).toBe(2 * 90 - 150);
  });

  it("stays where it is on a page that has no link in it", async () => {
    await act(async () => go("/nowhere"));
    expect(strip().scrollLeft).toBe(9 * 90 - 150);
  });
});

/** The tour and every view stand before the content, on every page. */
describe("the keyboard's way past the rail", () => {
  it("is the first stop, and leads to the page without a step in the history", async () => {
    const first = host.querySelector<HTMLElement>("a, button, input, [tabindex]")!;
    expect(first.textContent).toBe("Skip to the content");
    await act(async () => first.click());
    expect(document.activeElement).toBe(host.querySelector("main"));
    expect(window.location.hash).toBe("");
    expect(strip().querySelector(".is-active")!.textContent).toContain("Reentries");
  });
});

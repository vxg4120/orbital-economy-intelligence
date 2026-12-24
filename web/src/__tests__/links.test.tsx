// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, useNavigate, type NavigateFunction } from "react-router-dom";
import { beforeAll, expect, it, vi } from "vitest";
import App from "../App";
import { PAGES } from "../pages";
import theme from "../theme.css?raw";

vi.hoisted(() => vi.stubEnv("VITE_API_MOCK", "1"));
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

/** Each page, and what it has for a filter that finds nothing. */
const PARTS: Record<string, string> = {
  satelliteId: "1317", operatorId: "1", caseId: "201", slug: "spx", night: "2026-12-12", "*": "/nothing/here",
};
const ADDRESSES = [
  ...Object.keys(PAGES).map((path) => path.replace(/:(\w+)|\*/g, (all, part) => PARTS[part ?? all])),
  "/resolver/45440",
  "/resolver/1317?q=starlink",
  "/resolver?q=zzz",
  "/conflicts?tab=decay",
  "/operators?q=zzz",
  "/buses?q=zzz",
  "/filings?q=zzz",
  "/reachability?lat=52.5&lon=13.4&norad=25544",
];

/** Where the style sheet underlines a link that nobody points at. */
const UNDERLINED = [...theme.replace(/\/\*.*?\*\//gs, "").matchAll(/([^{}]+)\{[^{}]*text-decoration: underline/g)]
  .map(([, selector]) => selector.trim())
  .filter((selector) => selector !== "a:hover")
  .join();
/** Here a link has a line of its own, and what stands beside it in the page follows below. */
const ALONE = ".downlist__name";

beforeAll(async () => {
  window.scrollTo = () => {};
  localStorage.setItem("oei_tour_done", "1");
  for (const { View } of Object.values(PAGES)) await View.load();
}, 60_000);

let go: NavigateFunction;
const Go = () => ((go = useNavigate()), null);
/** Each page in turn, once its data are there. */
async function onEveryPage(look: (host: HTMLElement, at: string, arrived: () => Promise<void>) => unknown) {
  for (const at of ADDRESSES) {
    const host = document.body.appendChild(document.createElement("div"));
    const root = createRoot(host);
    const arrived = async () => {
      while (host.querySelector(".state--loading, .state--skeleton"))
        await act(() => new Promise<void>((later) => setTimeout(later, 20)));
    };
    await act(async () => root.render(<MemoryRouter initialEntries={[at]}><Go /><App /></MemoryRouter>));
    await arrived();
    await look(host, at, arrived);
    await act(async () => root.unmount());
    host.remove();
  }
}

/** Color alone tells many readers nothing. */
it("underlines every link that stands among other words", async () => {
  const words = (n: Node) => /[\p{L}\d]{2}/u.test(n.textContent!);
  let links = 0;
  const plain: string[] = [];
  await onEveryPage((host, at) => {
    for (const link of host.querySelectorAll(".view a:not(.chip)")) { // a chip has a border
      const around = link.parentElement!;
      const beside = [...around.childNodes].filter((n) => n !== link && words(n));
      // a link with a class of its own is mostly the name of a row, and what follows says more of it
      const inOneLine = link.className || around.matches(ALONE) ? beside.filter((n) => n instanceof Text) : beside;
      if (!inOneLine.length) continue;
      links++;
      if (!link.matches(UNDERLINED)) plain.push(`${at}: ${around.outerHTML}`);
    }
  });
  expect(plain).toEqual([]);
  expect(links).toBeGreaterThan(20);
}, 60_000);

/** The window's place came back, and in it a list that stood at its first row again. */
it("finds each list that scrolls by itself where it was left for another page", async () => {
  const found: string[] = [];
  await onEveryPage(async (host, at, arrived) => {
    const lists = () =>
      [...host.querySelectorAll<HTMLElement>(".results:not(.results--whole)")].filter((l) => l.querySelector('a[href^="/"]'));
    lists().forEach((list, i) => {
      list.scrollTop = 40 + i;
      list.dispatchEvent(new Event("scroll"));
    });
    const left = lists().map((_, i) => 40 + i);
    if (!left.length) return;
    await act(async () => go("/nothing/here"));
    await act(async () => go(-1));
    await arrived();
    expect(lists().map((list) => list.scrollTop), at).toEqual(left);
    found.push(at);
  });
  expect(found).toEqual(["/operators/1", "/buses/spx", "/filings", "/resolver/1317?q=starlink", "/filings?q=zzz"]);
}, 60_000);

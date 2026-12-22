// @vitest-environment jsdom
import { renderToStaticMarkup } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";
import type { DriveStep } from "driver.js";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { startTour } from "../lib/tour";

let steps: DriveStep[] = [];
vi.mock("driver.js", () => ({
  driver: () => ({
    setSteps: (all: DriveStep[]) => void (steps = all),
    drive: () => {},
    destroy: () => {},
  }),
}));
const tourAt = (width: number) => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: width <= Number(/\d+/.exec(query)![0]) }));
  startTour();
  return steps.find((s) => s.element === '[data-tour="nav"]')?.popover;
};
afterEach(() => void vi.unstubAllGlobals());

/** The step on the navigation stopped at eight sections when Starlink became the ninth. */
describe("the tour's step on the sections", () => {
  const rail = renderToStaticMarkup(
    <StaticRouter location="/">
      <App />
    </StaticRouter>,
  );
  const names = [...rail.matchAll(/class="navlink__name">([^<]+)</g)].map((m) => m[1]);

  it("names every one the navigation has, and counts them", () => {
    expect(names).toContain("Reentries");
    const { title, description } = tourAt(1440)!;
    expect(title).toBe(`${["Eight", "Nine", "Ten", "Eleven", "Twelve"][names.length - 8]} sections`);
    for (const name of names) expect(description).toContain(name);
  });

  it("is left out where the navigation is wider than the screen", () => {
    expect(tourAt(900)).toBeUndefined();
    expect(steps.some((s) => s.element === '[data-tour="resolver"]')).toBe(true);
  });
});

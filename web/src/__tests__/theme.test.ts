import { expect, it } from "vitest";
import css from "../theme.css?raw";

/** The rules of a style sheet, those inside a media query too: what each is for, and what it says. */
const rules = (sheet: string) =>
  [...sheet.replace(/\/\*[^]*?\*\//g, "").matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(
    ([, boxes, says]) => [boxes.split(",").map((box) => box.trim()), says] as const,
  );

const boxes = (sheet: string, that: RegExp) =>
  rules(sheet).flatMap(([names, says]) => (that.test(says) ? names : []));

/** Firefox and Safari break a page badly in a column of flex items, and Firefox moves a grid on whole:
    the hits of a search began on the second sheet. */
it("lays the parts of a page out as plain blocks on paper", () => {
  const paper = css.slice(css.lastIndexOf("@media print {"));
  expect(boxes(paper, /display: block/)).toEqual(
    expect.arrayContaining([".main", ".view", ".stack", ".resolver-grid", ".heatmap", ".heatmap__body"]),
  );
  // Firefox drew the map without its words
  expect(boxes(paper, /container-type: normal/)).toEqual([".heatmap"]);
});

/** By the width of its window Safari put the list beside the map on a sheet in portrait, one word wide. */
it("finds room for the map's list by the sheet, not by a media query", () => {
  const paper = css.slice(css.lastIndexOf("@media print {"), css.indexOf("@media print and (min-width: 901px)"));
  expect(boxes(paper, /display: inline-block/)).toEqual(expect.arrayContaining([".heatmap__plot", ".shells"]));
  const [plot] = rules(paper).filter(([names, says]) => names.join() === ".heatmap__plot" && /width/.test(says));
  expect(plot[1]).toMatch(/width: min\(532px, 100%\);\s*margin-right: 32px/);
  const [list] = rules(paper).filter(([names, says]) => names.join() === ".shells" && /width/.test(says));
  expect(list[1]).toMatch(/width: calc\(100% - 580px\);\s*min-width: min\(100%, max\(300px, \(900px - 100%\) \* 999\)\)/);
});

/** Firefox lost its count of a grid when a panel in it went on on the next sheet: what followed lay over
    the list. Floats go well, unless they are to stay whole. */
it("lets the panel beside a long list go on on the next sheet, in landscape", () => {
  const beside = css.slice(css.indexOf("@media print and (min-width: 901px)"));
  expect(boxes(css, /grid-template-columns: 1fr;/)).toContain(".grid--2"); // up to 900 px one stands below the other
  expect(boxes(beside, /display: flow-root/)).toEqual([".grid--2:has(.results)"]);
  expect(boxes(beside, /float: left;\s*width: calc\(50% - var\(--pad\) \/ 2\);\s*break-inside: auto/)).toEqual([
    ".grid--2:has(.results) > *",
  ]);
  // else what is left of the second panel goes on at the left
  expect(boxes(beside, /float: right/)).toEqual([".grid--2:has(.results) > * + *"]);
  // the map all but fills a sheet, and Safari left its title on the one before
  expect(boxes(beside, /break-before: page/)).toEqual([".panel:has(.heatmap)"]);
});

/** Nobody can scroll on paper. The footer lay over the hits of a search, which ran out of their box. */
it("prints a list as long as it is, also one that scrolls by itself on the screen", () => {
  const paper = css.lastIndexOf("@media print {");
  const short = boxes(css.slice(0, paper), /max-height: \d/);
  const whole = boxes(css.slice(paper), /max-height: none/);
  expect(short).toContain(".resolver-grid .results");
  // which is a .results too
  expect(short.filter((box) => !whole.includes(box))).toEqual([".reach-results"]);
});

/** Contrast themes leave a gradient out, and the page shone through the bars that stay in sight. */
it("gives those bars a color of their own in a contrast theme", () => {
  const contrast = css.slice(css.indexOf("@media (forced-colors: active)"));
  expect(boxes(contrast, /background-color: Canvas/)).toEqual([".topbar", ".verdict-bar"]);
});

/** A mistyped address of 72 letters made its page two phones wide. */
it("breaks a long word where a page repeats what it was asked for", () => {
  expect(boxes(css, /overflow-wrap: anywhere/)).toEqual(expect.arrayContaining([".state", ".vhead__desc"]));
});

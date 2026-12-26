import { coarsePointer } from "./pointer";

/** On a phone the keyboard lies over what a search has just found, and its "Search" key did nothing
    that one could see: every search here runs while one types. Now that key leaves the field, which
    puts the keyboard away. Beside a real keyboard the field keeps the focus, to go on typing. */
export function leaveSearchOnEnter({ key, isComposing, target }: KeyboardEvent): void {
  if (key !== "Enter" || isComposing) return;
  if (target instanceof HTMLInputElement && target.type === "search" && coarsePointer()) target.blur();
}

/** What scrolls sideways and may hold nothing that takes the focus. */
const SCROLLERS = ".topbar__tele, .table-wrap";

/** With the Tab key one reaches a box that scrolls and holds no link, and there the arrow keys move
    it. Chromium and Firefox see to that themselves; in Safari, what stood past the edge was out of
    reach. Asked at each press, before the focus moves, for a box may scroll only when it is narrow. */
export function reachScrollers(e: KeyboardEvent): void {
  if (e.key !== "Tab") return;
  for (const box of document.querySelectorAll<HTMLElement>(SCROLLERS)) {
    const stop =
      box.scrollWidth > box.clientWidth && !box.querySelector("a[href]:not([tabindex='-1']), button, [tabindex='0']");
    if (stop) box.tabIndex = 0;
    else box.removeAttribute("tabindex");
  }
}

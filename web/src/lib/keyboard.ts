import { coarsePointer } from "./pointer";

/** On a phone the keyboard lies over what a search has just found, and its "Search" key did nothing
    that one could see: every search here runs while one types. Now that key leaves the field, which
    puts the keyboard away. Beside a real keyboard the field keeps the focus, to go on typing. */
export function leaveSearchOnEnter({ key, isComposing, target }: KeyboardEvent): void {
  if (key !== "Enter" || isComposing) return;
  if (target instanceof HTMLInputElement && target.type === "search" && coarsePointer()) target.blur();
}

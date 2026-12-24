/* People double-click what one click opens. The page has changed by the second click, and that would
   press whatever has come under the pointer: the row above the wanted one, or a link on the page that
   has just opened. */

const CONTROL = "a, button, summary, tr";

let last: Element | null = null;

/** Listens on the window while a click is on its way down, so before anything else does. The second
    half of a double click counts only where the first one was. */
export function ignoreSecondClick(e: MouseEvent): void {
  const control = e.target instanceof Element ? e.target.closest(CONTROL) : null;
  if (e.detail < 2) last = control;
  else if (control && control !== last) {
    e.preventDefault();
    e.stopPropagation();
  }
}

import { flushSync } from "react-dom";

declare global {
  interface Window {
    /** What was pressed last while only the drawing was there (api/first_paint.py). */
    firstPress?: EventTarget | null;
  }
}

/** The page as the server drew it (api/first_paint.py) gives way to the app, in one step: `draw` puts
    the app into `root`, which shows the same (firstPaint.tsx). What a visitor has done in the
    meantime is not lost: the keyboard's place, what was typed, ticked or folded out, a strip that was
    moved, and the last button that was pressed, which could not do anything yet. */
export function takeOver(root: HTMLElement, draw: () => void): void {
  const elements = () => [...root.querySelectorAll<HTMLElement>("*")];
  const before = elements();
  const moved = before.map((el) => el.scrollLeft);
  const focused = document.activeElement;
  const pressed = window.firstPress instanceof Element ? window.firstPress.closest("button") : null;

  flushSync(draw);

  // the drawing's rules (theme.css) are no longer needed, but the view is on the screen already and
  // does not fade in once more
  delete root.dataset.drawn;
  root.querySelector<HTMLElement>(".fadein")?.style.setProperty("animation", "none");
  root.onclick = null;

  const after = elements();
  // what is clicked in the end, for that may change the page: the boxes, and then the button
  const clicks: HTMLElement[] = [];
  before.forEach((was, i) => {
    const now = after[i];
    if (now?.tagName !== was.tagName) return; // the app shows something else there
    if (moved[i]) now.scrollLeft = moved[i];
    if (was instanceof HTMLDetailsElement) (now as HTMLDetailsElement).open = was.open;
    if (was instanceof HTMLInputElement) {
      if (was.checked !== was.defaultChecked) clicks.push(now);
      if (was.value !== was.defaultValue) typeInto(now as HTMLInputElement, was.value);
    }
    if (was === focused) {
      now.focus({ preventScroll: true });
      // a field of another kind has no selection, and would not take one either
      if (was instanceof HTMLInputElement && was.selectionStart !== null) {
        (now as HTMLInputElement).setSelectionRange(was.selectionStart, was.selectionEnd);
      }
    }
  });
  const button = pressed ? after[before.indexOf(pressed)] : undefined;
  if (button?.tagName === "BUTTON") clicks.push(button);
  for (const element of clicks) element.click();
}

/** Text for a field of the app: past React, which would otherwise take it for its own, and then as if
    it had been typed there. */
function typeInto(field: HTMLInputElement, text: string): void {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field, text);
  field.dispatchEvent(new Event("input", { bubbles: true }));
}

import { flushSync } from "react-dom";
import { letGo } from "../hooks/useRouteScroll";

/* While the app is on its way the page is on the screen already, as the server drew it
   (api/first_paint.py), and people do not wait: they scroll, type, tick and press. `watch` notes what
   cannot be seen later, and `takeOver` puts the app in the place of the drawing, with all of that. */

declare global {
  interface Window {
    /** The elements of the drawing as it was sent, each with how far it was scrolled then. A
        translation or an extension may have added others in the meantime. */
    firstDrawn?: [element: HTMLElement, scrolled: number][];
    /** The button that was pressed last. */
    firstPress?: HTMLElement;
    /** The text for readers without script, whose place the drawing took. index.html shows it again
        when the app does not come. */
    firstText?: Element | null;
  }
}

/** Runs once the drawing stands. It is in the page as text (firstPaint.tsx), so it uses nothing from
    outside. */
export function watch(root: HTMLElement): void {
  window.firstDrawn = Array.from(root.querySelectorAll<HTMLElement>("*"), (el) => [el, el.scrollLeft]);
  root.onclick = (event) => {
    const button = (event.target as Element).closest("button");
    if (button) window.firstPress = button;
  };
  // a form whose fields have no names would only load the page again, and lose what they say
  root.onsubmit = (event) => {
    if (new FormData(event.target as HTMLFormElement).keys().next().done) event.preventDefault();
  };
}

/** `then` waits for what the change would break. A click that has begun in the drawing comes to nothing
    when that goes away under it, so its end is waited for: two seconds at most, for a browser may miss
    it. A number that is being typed can end in ".", which no script gets to see, so there it is the
    next pause. And one that has only begun, with "-", cannot be handed over at all: it gets ten
    seconds to become one. */
export function whenAtRest(root: HTMLElement, then: () => void): void {
  const since = performance.now();
  let typed = since;
  root.oninput = () => void (typed = performance.now());
  const look = () => {
    const now = performance.now();
    const pressing = now - since < 2000 && root.querySelector(":active");
    const number = root.querySelector<HTMLInputElement>("[type=number]:focus");
    const typing = number && now - typed < (number.validity.badInput ? 10_000 : 700);
    if (pressing || typing) setTimeout(look, 50);
    else then();
  };
  look();
}

/** The drawing gives way to the app in one step: `draw` puts the app into `root`, which shows the same
    (firstPaint.tsx). What a visitor has done in the meantime is not lost: where they have scrolled to,
    the keyboard's place, what was typed, ticked or folded out, a strip that was moved, and the last
    button that was pressed, which could not do anything yet. */
export function takeOver(root: HTMLElement, draw: () => void): void {
  const before = window.firstDrawn ?? [];
  const moved = before.map(([was]) => was.scrollLeft);
  const focused = document.activeElement;
  const pressed = window.firstPress;
  const top = window.scrollY;
  const begun = top > 0 || before.some(([was]) => was === focused);

  flushSync(draw);

  // the drawing's rules (theme.css) are no longer needed, but the view is on the screen already and
  // does not fade in once more
  delete root.dataset.drawn;
  root.querySelector<HTMLElement>(".fadein")?.style.setProperty("animation", "none");
  root.onclick = root.onsubmit = root.oninput = null;
  delete window.firstDrawn;
  delete window.firstPress;
  delete window.firstText;

  // a page that was loaded again goes to where it was left, but not under somebody who reads it
  if (begun) {
    letGo();
    window.scrollTo(0, top);
  }
  const after = [...root.querySelectorAll<HTMLElement>("*")];
  // what is clicked in the end, for that may change the page: the boxes, and then the button
  const clicks: HTMLElement[] = [];
  before.forEach(([was, start], i) => {
    const now = after[i];
    if (now?.tagName !== was.tagName) return; // the app shows something else there
    if (moved[i] !== start) now.scrollLeft = moved[i];
    if (was instanceof HTMLDetailsElement) (now as HTMLDetailsElement).open = was.open;
    if (was instanceof HTMLInputElement) {
      const field = now as HTMLInputElement;
      // the app has ticked it itself where the address says so
      if (was.checked !== was.defaultChecked && was.checked !== field.checked) clicks.push(field);
      if (was.value !== was.defaultValue) typeInto(field, was.value);
    }
    if (was === focused) {
      now.focus({ preventScroll: true });
      // a field of another kind has no selection, and would not take one either
      if (was instanceof HTMLInputElement && was.selectionStart !== null) {
        (now as HTMLInputElement).setSelectionRange(was.selectionStart, was.selectionEnd);
      }
    }
  });
  const button = after[before.findIndex(([was]) => was === pressed)];
  if (button?.tagName === "BUTTON") clicks.push(button);
  for (const element of clicks) element.click();
}

/** Text for a field of the app: past React, which would otherwise take it for its own, and then as if
    it had been typed there. */
function typeInto(field: HTMLInputElement, text: string): void {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field, text);
  field.dispatchEvent(new Event("input", { bubbles: true }));
}

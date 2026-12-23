import { flushSync } from "react-dom";

declare global {
  interface Window {
    /** What was pressed last while only the drawing was there (api/first_paint.py). */
    firstPress?: EventTarget | null;
  }
}

/** The page as the server drew it (api/first_paint.py) gives way to the app, in one step: `draw` puts
    the app into `root`, which shows the same (firstPaint.tsx). What a visitor has done in the
    meantime is not lost: the keyboard's place, what was typed, a strip that was moved, and the last
    button that was pressed, which could not do anything yet. */
export function takeOver(root: HTMLElement, draw: () => void): void {
  const elements = () => [...root.querySelectorAll<HTMLElement>("*")];
  const before = elements();
  const focus = before.indexOf(document.activeElement as HTMLElement);
  const press = window.firstPress instanceof Element ? window.firstPress.closest("button") : null;
  const pressed = press ? before.indexOf(press) : -1;
  const typed = before.flatMap((el, i) =>
    el instanceof HTMLInputElement && el.value !== el.defaultValue ? [{ i, el }] : [],
  );
  const moved = before.flatMap((el, i) => (el.scrollLeft ? [{ i, to: el.scrollLeft }] : []));

  flushSync(draw);

  // the drawing's rules (theme.css) are no longer needed, but the view is on the screen already and
  // does not fade in once more
  delete root.dataset.drawn;
  root.querySelector<HTMLElement>(".fadein")?.style.setProperty("animation", "none");
  root.onclick = null;

  // what stood at that place in the drawing, if the app has the same there
  const after = elements();
  const same = (i: number) => (after[i]?.tagName === before[i]?.tagName ? after[i] : undefined);
  for (const { i, to } of moved) {
    const strip = same(i);
    if (strip) strip.scrollLeft = to;
  }
  for (const { i, el } of typed) {
    const field = same(i);
    if (!field) continue;
    // past React, which would otherwise take the text for its own, and then as if typed there
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field, el.value);
    field.dispatchEvent(new Event("input", { bubbles: true }));
  }
  const holder = same(focus);
  holder?.focus({ preventScroll: true });
  if (holder instanceof HTMLInputElement) {
    const { selectionStart, selectionEnd } = before[focus] as HTMLInputElement;
    // a field of another kind has none, and would not take one either
    if (selectionStart !== null) holder.setSelectionRange(selectionStart, selectionEnd);
  }
  same(pressed)?.click();
}

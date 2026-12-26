import { useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";

/** What a panel has on a sheet of A4 or Letter, in CSS pixels. */
const PAPER_W = 660;

/** The rendered content width of an element, kept current with a ResizeObserver. Charts draw
    in real pixels from it, so their 10 to 11px labels stay legible on a phone instead of
    shrinking with a scaled viewBox. Zero until the first measurement.

    Paper is narrower than most windows, and a picture that does not fit it shrinks the whole page.
    So a wide one is drawn again before the page is printed. One that finds less room still (two
    side by side) shrinks alone, which takes a viewBox (theme.css). */
export function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => setWidth(Math.floor(el.clientWidth));
    measure();
    // at once: the browser lays the page out for the printer right after the event
    const toPaper = () => flushSync(() => setWidth((w) => Math.min(w, PAPER_W)));
    window.addEventListener("beforeprint", toPaper);
    window.addEventListener("afterprint", measure);
    // Firefox says `afterprint` while the page is still laid out for the paper. (Safari 13 cannot tell.)
    const print = window.matchMedia?.("print");
    const toScreen = (e: MediaQueryListEvent) => void (e.matches || measure());
    print?.addEventListener?.("change", toScreen);
    const ro =
      typeof ResizeObserver === "undefined"
        ? null
        : new ResizeObserver((entries) => {
            const w = entries[0]?.contentRect.width;
            if (w !== undefined) setWidth(Math.floor(w));
          });
    ro?.observe(el);
    return () => {
      ro?.disconnect();
      window.removeEventListener("beforeprint", toPaper);
      window.removeEventListener("afterprint", measure);
      print?.removeEventListener?.("change", toScreen);
    };
  }, []);
  return [ref, width] as const;
}

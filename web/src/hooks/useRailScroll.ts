import { useEffect, useRef, type RefObject } from "react";
import { useLocation } from "react-router-dom";

/** Bring an item to the middle of its strip. The strip has to be positioned (theme.css), for
    offsetLeft counts from the nearest box that is. This goes into the page as text as well
    (firstPaint.tsx), so it uses nothing from outside. */
export function toMiddle(strip: HTMLElement | null, item: string): void {
  const at = strip?.querySelector<HTMLElement>(item);
  if (strip && at) strip.scrollLeft = at.offsetLeft - (strip.clientWidth - at.offsetWidth) / 2;
}

/** On a phone a row of tabs can be wider than the screen, and the open one can lie past the edge
    when the address opened it. The strip brings it to the middle each time `open` changes; the page
    itself does not move. */
export function useOpenInStrip<T extends HTMLElement>(item: string, open: string): RefObject<T> {
  const ref = useRef<T>(null);
  useEffect(() => toMiddle(ref.current, item), [item, open]);
  return ref;
}

/** The link to the page that is open, in the rail. */
export const OPEN_LINK = ".navlink.is-active";

/** Up to 900px the rail is such a strip (theme.css), with a link to every page. */
export const useRailScroll = (): RefObject<HTMLElement> =>
  useOpenInStrip(OPEN_LINK, useLocation().pathname);

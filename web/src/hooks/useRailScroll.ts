import { useEffect, useRef, type RefObject } from "react";
import { useLocation } from "react-router-dom";

/** On a phone a row of tabs can be wider than the screen, and the open one can lie past the edge
    when the address opened it. The strip brings it to the middle each time `open` changes; the page
    itself does not move. The strip has to be positioned (theme.css), for offsetLeft counts from the
    nearest box that is. */
export function useOpenInStrip<T extends HTMLElement>(item: string, open: string): RefObject<T> {
  const ref = useRef<T>(null);
  useEffect(() => {
    const strip = ref.current;
    const at = strip?.querySelector<HTMLElement>(item);
    if (strip && at) strip.scrollLeft = at.offsetLeft - (strip.clientWidth - at.offsetWidth) / 2;
  }, [item, open]);
  return ref;
}

/** Up to 900px the rail is such a strip (theme.css), with a link to every page. */
export const useRailScroll = (): RefObject<HTMLElement> =>
  useOpenInStrip(".navlink.is-active", useLocation().pathname);

import { useEffect, useRef, type RefObject } from "react";
import { useLocation } from "react-router-dom";

/** Up to 900px the rail is a strip wider than the screen (theme.css), and its link to the open page
    can lie past the edge. The strip brings it to the middle; the page itself does not move. */
export function useRailScroll(): RefObject<HTMLElement> {
  const rail = useRef<HTMLElement>(null);
  const { pathname } = useLocation();
  useEffect(() => {
    const strip = rail.current;
    const open = strip?.querySelector<HTMLElement>(".navlink.is-active");
    if (strip && open) strip.scrollLeft = open.offsetLeft - (strip.clientWidth - open.offsetWidth) / 2;
  }, [pathname]);
  return rail;
}

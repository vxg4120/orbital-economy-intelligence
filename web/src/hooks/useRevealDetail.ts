import { useEffect, useRef, useState, type RefObject } from "react";
import { useLocation } from "react-router-dom";
import { cameBack } from "./useRouteScroll";

type Id = string | number | null | undefined;

/** The least of the window that must be left under a heading for it to count as in sight: a
    heading on the bottom edge does not tell anybody that something opened. */
const ROOM_PX = 120;
/** Air above the heading once the window has moved, so the edge of its panel shows too. */
const GAP_PX = 24;
/** A window that is further than this from where it was at the pick was moved by the reader. */
const MOVED_PX = 8;

/** Whether a heading at `top` to `bottom` in the window is out of sight, under the sticky top bar
    (`inset`) or too low to be noticed. */
export function needsReveal(top: number, bottom: number, inset: number, viewport: number): boolean {
  return top < inset || bottom + ROOM_PX > viewport;
}

/** Whether the keyboard leads to it, and not only a script, as to a heading. */
const isControl = (el: Element | null) => el instanceof HTMLElement && el.tabIndex >= 0;

/**
 * Show the detail a visitor picked from a list that stays on the page above it (the resolver's hits,
 * the satellites and the passes of Reachability). It can open far below the click, which then seems
 * to have done nothing. Put the returned ref on the detail's heading:
 *
 *     const heading = useRevealDetail({
 *       id: idNum,
 *       ready: !search.loading && !detail.loading && detail.data !== null,
 *     });
 *     ...
 *     <h1 ref={heading} className="idhead__name">
 *
 * When `id` changes and `ready` turns true, the heading is scrolled into sight if it is out of it,
 * at once under prefers-reduced-motion, and it takes the focus, so a screen reader reads it and
 * the keyboard goes on from there. The same happens on a first load with an id in the address,
 * and when the item that is already open is picked again.
 *
 * `ready` must wait for the list as well as the detail: a list that lands second pushes the
 * heading out of sight again. It can go false and true again afterwards (a page of the list, a
 * sort), because every pick is shown once. The ref can go on any element, so a view that also wants
 * to show "not found" can put it on the wrapper around the detail and its error.
 *
 * It leaves the window alone when the visitor came back to the page (useRouteScroll returns them to
 * the place they left), and when they have scrolled, or moved on to another control, while the detail
 * loaded. The route's own scroll and focus run before this in the same navigation, so the two never
 * compete.
 */
export function useRevealDetail<T extends HTMLElement = HTMLHeadingElement>({
  id,
  ready,
}: {
  id: Id;
  ready: boolean;
}): RefObject<T> {
  const ref = useRef<T>(null);
  const { key, pathname, search } = useLocation();
  const address = pathname + search;
  const last = useRef<{ id: Id; key: string; address: string } | null>(null);
  // The pick that is still to be shown. It is state and not a ref because `ready` is stale in the
  // render that changes the id: useApi drops the old detail one render later, so the pick is only
  // looked at from the next render on.
  const [pick, setPick] = useState<{ id: Id; focus: Element | null; y: number } | null>(null);

  useEffect(() => {
    const before = last.current;
    last.current = { id, key, address };
    const again = before !== null && before.key !== key && before.address === address;
    if (before === null || before.id !== id || again) {
      // A page opens at its top. One that is further down already was scrolled before the app was
      // there (lib/takeOver.ts).
      const y = before === null ? 0 : window.scrollY;
      setPick(id === null || id === undefined ? null : { id, focus: document.activeElement, y });
    }
  }, [id, key, address]);

  useEffect(() => {
    const el = ref.current;
    if (!pick || pick.id !== id || !ready || !el) return;
    setPick(null);
    if (cameBack()) return;
    const focus = document.activeElement;
    if (focus !== pick.focus && isControl(focus)) return;

    const box = el.getBoundingClientRect();
    const inset = document.querySelector(".topbar")?.getBoundingClientRect().bottom ?? 0;
    const moved = Math.abs(window.scrollY - pick.y) > MOVED_PX;
    if (!moved && needsReveal(box.top, box.bottom, inset, window.innerHeight)) {
      const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      window.scrollTo({
        top: window.scrollY + box.top - inset - GAP_PX,
        behavior: still ? "auto" : "smooth",
      });
    }
    el.tabIndex = -1;
    el.focus({ preventScroll: true });
  }, [pick, id, ready]);

  return ref;
}

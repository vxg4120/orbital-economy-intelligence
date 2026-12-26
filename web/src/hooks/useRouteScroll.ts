import { useLayoutEffect } from "react";
import { useLocation, useNavigationType, type Location, type NavigationType } from "react-router-dom";
import { REQUEST_TIMEOUT_MS } from "../api/client";
import { readSession, writeSession } from "../lib/session";

/* Where a page opens, and where Back puts the reader. App calls useRouteScroll() once; a view
   never scrolls or focuses on a route change itself.

   Without this a link followed from far down one page opened the next one at the old position, cut
   to its height, and Back landed wherever the browser could get to before the data had arrived.
   React Router's own ScrollRestoration needs a data router, and the app runs on BrowserRouter.

   - A link to another page opens it at the top, and so does one to the page that is open.
   - A change of the query alone (a tab, a page of a list, a search) moves nothing, unless it opens
     something else: a maker and a bus can have one address but for the kind.
   - Picking a hit of the resolver's search moves nothing either: the card opens on the same page,
     beside the hits or under them, and useRevealDetail brings it into sight.
   - Back, Forward and a reload return to the place that was left, as soon as the page is tall
     enough to hold it. After about two seconds, or once the reader scrolls, it is let go.

   After a link to another page the focus goes to the new page's heading, unless what had it is
   still there (a rail link, Next on a review case). */

export type ScrollRule = "top" | "stay" | "return";

const segments = (path: string) => path.split("/").filter(Boolean);

/** What a route change does to the window, by the kind of navigation and the two addresses. */
export function scrollRule(action: `${NavigationType}`, from: string, to: string): ScrollRule {
  if (action === "POP") return "return";
  const [[wasPath, was = ""], [isPath, is = ""]] = [from.split("?"), to.split("?")];
  const [a, b] = [segments(wasPath), segments(isPath)];
  const said = (name: string, query: string) => new URLSearchParams(query).get(name);
  if (a[0] === "resolver" && b[0] === "resolver" && b.length > 1 && said("q", is) !== null) return "stay";
  if (a.join("/") !== b.join("/") || was === is) return "top";
  return b[0] === "buses" && b.length > 1 && said("kind", was) !== said("kind", is) ? "top" : "stay";
}

const STORE = "oei_scroll";
const PATIENCE_MS = 2000;
/** A page can come back a little shorter than it was left (a row less, a line that wraps
    differently), and its last lines still count as reached. */
const SLACK_PX = 100;

/* The window has one scroll position, so its memory is the module's. */

/** Where the reader left each history entry. An entry is in here only once it was left, so
    finding one means that the reader is coming back to it. A list that scrolls by itself has a place
    of its own beside its entry's ("<entry> <list>", components/ScrollList.tsx). */
const left = new Map<string, number>();
let here: { id: string; address: string } | null = null;
/** The last position the reader saw. It comes from the scroll event, because once the new page has
    rendered, window.scrollY is already cut to its height. */
let lastY = 0;
/** The place a return is still working towards. Leaving again before it is reached keeps it. */
let target: number | null = null;
let returned = false;
let stopReturn = () => {};
let stopFocus = () => {};

/** The reader has begun before the app was there (lib/takeOver.ts), and stays where they are. */
export const letGo = (): void => stopReturn();

/** Whether the page on screen is one the reader came back to and whose place was given back.
    useRevealDetail leaves the window alone then. */
export function cameBack(): boolean {
  return returned;
}

/** The first entry of every document has the key "default", so its path tells it apart. */
function entryId(l: Location): string {
  return l.key === "default" ? `default:${l.pathname}` : l.key;
}

export const placeIn = (l: Location, list: string) => left.get(`${entryId(l)} ${list}`);
export const keepPlaceIn = (l: Location, list: string, y: number) => void left.set(`${entryId(l)} ${list}`, y);

/** Take back the places kept through a reload, or through a visit to another site. */
function recall(id: string): void {
  const kept = readSession(STORE);
  if (kept && typeof kept === "object") {
    for (const [entry, y] of Object.entries(kept)) if (typeof y === "number") left.set(entry, y);
  }
  // a fresh visit to an address seen earlier in this tab starts at its top
  const [load] = performance.getEntriesByType?.("navigation") ?? [];
  const type = (load as PerformanceNavigationTiming | undefined)?.type;
  if (type === "reload" || type === "back_forward") return;
  for (const entry of [...left.keys()]) if (entry.split(" ")[0] === id) left.delete(entry);
}

function keep(): void {
  if (here) writeSession(STORE, { ...Object.fromEntries(left), [here.id]: target ?? lastY });
}

/** Run `step` now and once a frame until it returns true, the time is up, or the returned function
    stops it; then `end`. The step runs before the clock is read, so a tab that was in the
    background gets its try when it is looked at again. */
function untilDone(patienceMs: number, step: () => boolean, end: () => void = () => {}): () => void {
  const deadline = performance.now() + patienceMs;
  let frame = 0;
  let over = false;
  const stop = () => {
    if (over) return;
    over = true;
    cancelAnimationFrame(frame);
    end();
  };
  const run = () => {
    if (step() || performance.now() >= deadline) stop();
    else frame = requestAnimationFrame(run);
  };
  run();
  return stop;
}

const SCROLL_KEYS = ["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " ", "Tab"];

function readerScrolls(e: Event): boolean {
  // a trackpad's swipe back goes on sending sideways wheel events to the page it opens
  if (e instanceof WheelEvent) return Math.abs(e.deltaY) > Math.abs(e.deltaX);
  if (e instanceof KeyboardEvent) return SCROLL_KEYS.includes(e.key);
  return true;
}

function returnTo(place: number): void {
  let seen = { y: 0, height: -1 };
  let reached = false;
  let stop = () => {};
  const onReader = (e: Event) => {
    if (readerScrolls(e)) stop();
  };
  const signs = ["wheel", "touchmove", "pointerdown", "keydown"];
  for (const s of signs) window.addEventListener(s, onReader, { capture: true, passive: true });
  target = place;
  returned = true;
  stop = stopReturn = untilDone(
    PATIENCE_MS,
    () => {
      const height = document.documentElement.scrollHeight;
      // the window moved on a page that did not change: that was the reader (the scrollbar, a find)
      if (height === seen.height) return Math.abs(window.scrollY - seen.y) > 1;
      // The page changed. Tall enough, it goes to the place, again if it was there before: panels
      // above it that land late push it down. Too short, it waits at the top.
      if (height - window.innerHeight + SLACK_PX >= place) {
        window.scrollTo(0, place);
        reached = true;
      } else if (!reached) {
        window.scrollTo(0, 0);
      }
      seen = { y: window.scrollY, height };
      return false;
    },
    () => {
      for (const s of signs) window.removeEventListener(s, onReader, { capture: true });
      target = null;
      returned = reached;
    },
  );
}

/** Whether the keyboard has somewhere to go on from: not from the body, and not from an element
    that is not drawn (while the code of a view loads, the old view is hidden and still there). */
const holdsFocus = (el: Element | null): el is Element =>
  el !== null && el !== document.body && el.getClientRects().length > 0;

/** The link that was followed goes with its page, and the focus would fall to the body: a keyboard
    starts over from the top bar, and a screen reader says nothing. The new heading takes it. */
function focusHeading(): void {
  let holder = document.activeElement;
  // the rail and the top bar outlive every page
  if (holdsFocus(holder) && !holder.closest("main")) return;
  // So do the colophon and the list under an open item, but the link that was followed there is now
  // far down a page that opened at its top.
  if (holder instanceof HTMLElement && holder.matches("main a, main tr")) holder.blur();
  const settled = performance.now() + PATIENCE_MS;
  let first = true;
  // some headings come with the data (a review case), so the wait is as long as a request may take
  stopFocus = untilDone(REQUEST_TIMEOUT_MS, () => {
    // a view that stays (the next review case) still shows its old heading before it renders again
    if (first) {
      first = false;
      return false;
    }
    const now = document.activeElement;
    // Still where it was: that can go too, a moment after the address, so it is watched for a
    // while. Anywhere else is the choice of the view, or of the reader, and better.
    if (holdsFocus(now)) return now !== holder || performance.now() >= settled;
    // a page about one thing can have its heading before it knows what to call it (Name.tsx)
    const heading = document.querySelector<HTMLElement>("main h1:not([data-arriving])");
    if (heading) {
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
      holder = heading;
    }
    return false;
  });
}

/** The address changed; the new view is in the document and not painted yet. */
function arrive(action: `${NavigationType}`, to: Location): void {
  const from = here;
  here = { id: entryId(to), address: to.pathname + to.search };
  const rule = from ? scrollRule(action, from.address, here.address) : "return";
  // The same page under a rewritten address (a search being typed): nothing moves, and a return
  // that is still under way goes on. Once it is over, the reader is no longer on the way back, and
  // the row they pick again is shown (a Link to the open address replaces it).
  if (action === "REPLACE" && rule === "stay") {
    if (target === null) returned = false;
    return;
  }

  if (from) left.set(from.id, target ?? lastY);
  else recall(here.id);
  stopReturn();
  stopFocus();
  returned = false;

  const place = rule === "return" ? left.get(here.id) : undefined;
  if (place !== undefined) returnTo(place);
  else if (from && rule !== "stay") window.scrollTo(0, 0);
  if (rule === "top") focusHeading();
  lastY = window.scrollY;
}

export function useRouteScroll(): void {
  const to = useLocation();
  const action = useNavigationType();

  useLayoutEffect(() => {
    const before = window.history.scrollRestoration;
    window.history.scrollRestoration = "manual";
    const onScroll = () => {
      lastY = window.scrollY;
    };
    // a phone drops a tab in the background without another word, so its places are kept then too
    const onHidden = () => {
      if (document.visibilityState === "hidden") keep();
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("pagehide", keep);
    document.addEventListener("visibilitychange", onHidden);
    return () => {
      window.history.scrollRestoration = before;
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("pagehide", keep);
      document.removeEventListener("visibilitychange", onHidden);
      stopReturn();
      stopFocus();
      left.clear();
      here = null;
      returned = false;
    };
  }, []);

  // before the paint, so the new page is never drawn at the old position
  useLayoutEffect(() => arrive(action, to), [to]); // eslint-disable-line react-hooks/exhaustive-deps
}

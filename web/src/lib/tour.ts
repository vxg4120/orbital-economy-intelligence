/* =============================================================================
   First-visit guided tour (driver.js — MIT-licensed, ~5kb). A short, jargon-light
   walkthrough of the Overview page: it auto-runs once (gated by a localStorage
   flag) and can be replayed anytime from the "?" button in the top bar.
   The popover is repainted for the terminal palette in theme.css (.oei-tour).
   ============================================================================= */
import { driver, type Driver, type DriveStep } from "driver.js";
import "driver.js/dist/driver.css";

const TOUR_FLAG = "oei_tour_done";

const STEPS: DriveStep[] = [
  {
    popover: {
      title: "Welcome to the Orbital Economy Terminal",
      description:
        "This is an identity graph over more than 70,000 cataloged objects, which it reconciles from SATCAT, GCAT and Space-Track decay messages into one resolved record per physical object. Here's a one-minute tour.",
    },
  },
  {
    element: '[data-tour="stats"]',
    popover: {
      title: "Recent activity at a glance",
      description:
        "What happened in orbit recently: payloads launched and reentered, the active fleet, and the new payloads still waiting for the catalogs to name their company owner. The stories below explain each number.",
      side: "bottom",
      align: "start",
    },
  },
  {
    element: '[data-tour="nav"]',
    popover: {
      title: "Eleven sections",
      description:
        "Overview is the front page. Resolver looks up one object, Conflicts shows where the catalogs disagree, Operators maps who owns what, and Review is where hard identity cases get a human verdict. Buses scores spacecraft platforms, Reachability shows what is overhead from a spot on Earth, and Filings is the FCC's queue of satellite applications that wait for a decision. Starlink counts the largest fleet, Reentries lists what is predicted to come down next, and Changes tells night by night what the catalogs changed.",
      side: "right",
      align: "start",
    },
  },
  {
    element: '[data-tour="conflicts"]',
    popover: {
      title: "Under the hood: the catalogs disagree",
      description:
        "The sources rarely tell the same story. This surfaces their disagreements about status, decay and stale ownership, and every number traces back to which source said what.",
      side: "top",
      align: "start",
    },
  },
  {
    element: '[data-tour="resolver"]',
    popover: {
      title: "Start with the Resolver",
      description:
        "Look up any object to see who-says-what across the catalogs, plus its full ownership history over time.",
      side: "right",
      align: "center",
    },
  },
  {
    popover: {
      title: "That's the tour",
      description:
        "Everything here is read-only and sourced — no edits, no guesses. Built solo. Press the “?” in the top bar to replay this anytime.",
    },
  },
];

/** The tour started last, or null once endTour has closed it. One that the visitor has closed can
    stay here: to destroy it again does nothing. */
let running: Driver | null = null;
/** Ends the wait of a first visit's tour that has not begun yet. */
let stopWaiting = () => {};

/** Close the tour, or call it off while it still waits for the page. App does this on every
    navigation: the panels and links it points at can be clicked, and the overlay would lie over
    the page that opens. */
export function endTour(): void {
  stopWaiting();
  const open = running;
  running = null;
  open?.destroy();
}

/** Build and run the tour. Safe to call repeatedly (each call is a fresh instance, in place of one
    that is open or about to open). The flag is written here, so a visit that left before the data
    landed gets the tour next time, and one that opened it with the "?" does not get it twice. */
export function startTour(): void {
  endTour();
  try {
    localStorage.setItem(TOUR_FLAG, "1");
  } catch {
    /* ignore */
  }
  const opener = document.activeElement;
  running = driver({
    showProgress: true,
    animate: true,
    overlayColor: "#05070a",
    overlayOpacity: 0.72,
    stagePadding: 6,
    stageRadius: 4,
    popoverClass: "oei-tour",
    progressText: "{{current}} / {{total}}",
    nextBtnText: "Next →",
    prevBtnText: "← Back",
    doneBtnText: "Done",
    // The library focuses the first button of every step, which is the one that closes the tour, so
    // Enter ended it. Once the library is through, the focus goes to "Next".
    onPopoverRender: ({ nextButton }) => queueMicrotask(() => nextButton.focus()),
    // The library marks what a step points at as a button that has opened something, also a panel or
    // the empty place in the middle of the screen, which a screen reader is then told as well.
    onHighlighted: () => {
      const at = document.querySelector(".driver-active-element");
      at?.removeAttribute("aria-haspopup");
      at?.removeAttribute("aria-expanded");
    },
    // When the visitor closes the tour, the focus goes back to the "?". The library gives it to a
    // button of the step before, which is gone. On the way to another page it goes to the heading.
    onDestroyed: () => {
      if (running && opener instanceof HTMLElement) opener.focus({ preventScroll: true });
    },
  });
  // Under 900px the rail is a horizontal strip wider than the screen (885px of nav in
  // 390px), so a step spotlighting the whole strip points at mostly off-screen items:
  // skip it there. The Resolver step still anchors on its own (visible) nav item.
  const narrow = window.matchMedia("(max-width: 900px)").matches;
  // The "?" is on every page and two panels are only on the Overview. Anywhere else a step whose
  // panel is missing would talk about "the stories below" over a page that has none. On the
  // Overview all stay in: a panel can still be loading when the visitor opens the tour.
  const overview = window.location.pathname === "/";
  const steps = STEPS.filter(
    ({ element }) =>
      !(narrow && element === '[data-tour="nav"]') &&
      (overview || !element || document.querySelector(element as string) !== null),
  );
  // The step on the conflicts scrolls far down the Overview. The last step goes back to where the
  // tour began, so that "Done" leaves the visitor at the start of the page and not at its end.
  const from = window.scrollY;
  steps.push({ ...steps.pop(), onHighlightStarted: () => window.scrollTo(0, from) });
  running.setSteps(steps);
  running.drive();
}

/** Wait for the anchors to mount (Overview data is async; a cold API can take ten seconds),
    then run once. Gives up quietly when they never appear, rather than driving a tour whose
    steps point at nothing. Returns a cancel for the caller's unmount. */
function whenReady(selectors: string[], run: () => void, tries = 80): () => void {
  let timer = 0;
  const tick = (left: number) => {
    if (selectors.every((sel) => document.querySelector(sel))) {
      run();
      return;
    }
    if (left <= 0) return;
    timer = window.setTimeout(() => tick(left - 1), 150);
  };
  tick(tries);
  return () => window.clearTimeout(timer);
}

/** Auto-start on the first visit only, and only on the Overview landing page. Returns a cancel for
    the caller's unmount. */
export function maybeAutoStartTour(): () => void {
  try {
    if (localStorage.getItem(TOUR_FLAG)) return () => {};
  } catch {
    return () => {}; // storage blocked → don't nag, don't crash
  }
  if (window.location.pathname !== "/") return () => {};
  stopWaiting = whenReady(['[data-tour="stats"]', '[data-tour="conflicts"]'], startTour);
  return stopWaiting;
}

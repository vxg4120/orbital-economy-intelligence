import { renderToString } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";
import App from "./App";
import { OPEN_LINK, toMiddle } from "./hooks/useRailScroll";
import { fullDate } from "./lib/stories";
import { watch } from "./lib/takeOver";
import { FRAME_ASKS, PAGES } from "./pages";

/* What a visitor sees before any script has run. The build calls firstPaints() (vite.config.ts) and
   writes the answer to dist/first-paint.json, and the server puts the page's own part of it into
   what it sends (api/first_paint.py). It is the app itself, drawn at the page's address before any
   answer is there, so the app shows the same when it takes over (lib/takeOver.ts), and nothing
   moves. */

export interface FirstPaint {
  /** the page's pattern (pages.ts) */
  path: string;
  /** the file of its view */
  file: string;
  /** What it asks for at once: addresses on this server. */
  asks: string[];
  /** Where the page tells its name or its address, it says NAME, and the server puts it there. */
  html: string;
  /** Script for when that stands: it does to the strip of views what the app does, and keeps note of
      what a visitor does until the app is there. */
  settle: string;
}

export const NAME = "{name}";

/** A page that is about one thing is drawn at some address of its kind. `says` is what the page takes
    from that address and shows, and it gives way to NAME. Where the heading is a name that only the
    server can tell (components/Name.tsx), it is NAME from the start. */
const DRAWN_AT: Readonly<Record<string, { address: string; says?: string; named?: boolean }>> = {
  "/resolver/:satelliteId": { address: "/resolver/1", named: true },
  "/operators/:operatorId": { address: "/operators/1", named: true },
  "/review/:caseId": { address: "/review/1" },
  "/buses/:slug": { address: "/buses/x", named: true },
  "/changes/:night": { address: "/changes/2026-12-22", says: fullDate("2026-12-22") },
  "*": { address: "/no/such/page", says: "/no/such/page" },
};

export async function firstPaints(): Promise<FirstPaint[]> {
  await Promise.all(Object.values(PAGES).map((page) => page.View.load()));
  try {
    return Object.entries(PAGES).map(([path, { file, asks }]) => {
      const { address, says, named } = DRAWN_AT[path] ?? { address: path };
      globalThis.firstName = named ? NAME : undefined;
      // not renderToStaticMarkup, which joins the pieces of a sentence: a line can break elsewhere then
      const html = renderToString(
        <StaticRouter location={address}>
          <App />
        </StaticRouter>,
      );
      return {
        path,
        file,
        // its own first: they are what the reader waits for
        asks: [...asks, ...FRAME_ASKS].map((ask) => `/api${ask}`),
        html: says ? html.replaceAll(says, NAME) : html,
        settle:
          `(${toMiddle})(document.querySelector(".rail"),${JSON.stringify(OPEN_LINK)});` +
          `(${watch})(document.getElementById("root"))`,
      };
    });
  } finally {
    delete globalThis.firstName;
  }
}

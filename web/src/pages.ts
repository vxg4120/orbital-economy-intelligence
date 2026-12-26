import { matchRoutes } from "react-router-dom";
import { lazyView, type View } from "./lib/lazyView";

export interface Page {
  View: View;
  /** The file of the view in src/views. Its script has a name of its own in every build, which the
      build looks up here (vite.config.ts). */
  file: string;
  /** What the page asks the API for first, written as the app writes it. The server has the browser
      ask for it before the app is there (api/first_paint.py), and the app picks the answers up
      (firstData in api/client.ts). `:name` stands for a part of the page's address, and in a query
      for a parameter of it. An ask with values of its own in the query is for the plain address. */
  asks: readonly string[];
}

// each view has a file of its own, so a page loads its code and no other's
const Overview = lazyView(() => import("./views/Overview").then((m) => m.Overview));
const Resolver = lazyView(() => import("./views/Resolver").then((m) => m.Resolver));
const Conflicts = lazyView(() => import("./views/Conflicts").then((m) => m.Conflicts));
const Operators = lazyView(() => import("./views/Operators").then((m) => m.Operators));
const Review = lazyView(() => import("./views/Review").then((m) => m.Review));
const ReviewCase = lazyView(() => import("./views/ReviewCase").then((m) => m.ReviewCase));
const Buses = lazyView(() => import("./views/Buses").then((m) => m.Buses));
const Reachability = lazyView(() => import("./views/Reachability").then((m) => m.Reachability));
const Filings = lazyView(() => import("./views/Filings").then((m) => m.Filings));
const Starlink = lazyView(() => import("./views/Starlink").then((m) => m.Starlink));
const Reentries = lazyView(() => import("./views/Reentries").then((m) => m.Reentries));
const Changes = lazyView(() => import("./views/Changes").then((m) => m.Changes));
const Night = lazyView(() => import("./views/Changes").then((m) => m.Night));
const NotFound = lazyView(() => import("./views/NotFound").then((m) => m.NotFound));

/** Every page by its pattern. The one with an open item and the one without are two pages here, and
    one entry in the server's route table (public/seo-routes.json). */
export const PAGES: Readonly<Record<string, Page>> = {
  "/": { View: Overview, file: "Overview", asks: ["/stories"] },
  "/resolver": { View: Resolver, file: "Resolver", asks: [] },
  "/resolver/:satelliteId": {
    View: Resolver,
    file: "Resolver",
    asks: ["/satellites/:satelliteId"],
  },
  "/conflicts": {
    View: Conflicts,
    file: "Conflicts",
    asks: ["/conflicts/status?limit=50&offset=0"],
  },
  "/operators": {
    View: Operators,
    file: "Operators",
    asks: ["/operators?limit=100&offset=0&sort=fleet"],
  },
  "/operators/:operatorId": {
    View: Operators,
    file: "Operators",
    asks: ["/operators/:operatorId"],
  },
  "/review": {
    View: Review,
    file: "Review",
    asks: ["/review/stats", "/review/cases?only=unlabeled&limit=50&offset=0"],
  },
  "/review/:caseId": { View: ReviewCase, file: "ReviewCase", asks: ["/review/cases/:caseId"] },
  "/buses": {
    View: Buses,
    file: "Buses",
    asks: ["/buses?group=manufacturer&sort=fleet&min_n=5&limit=50&offset=0&dir=desc"],
  },
  "/buses/:slug": { View: Buses, file: "Buses", asks: ["/buses/:slug?kind=:kind"] },
  "/reachability": { View: Reachability, file: "Reachability", asks: [] },
  "/filings": {
    View: Filings,
    file: "Filings",
    asks: ["/filings/pending?limit=100&offset=0"],
  },
  "/starlink": { View: Starlink, file: "Starlink", asks: ["/starlink"] },
  "/reentries": { View: Reentries, file: "Reentries", asks: ["/reentries/upcoming"] },
  "/changes": { View: Changes, file: "Changes", asks: ["/nights?limit=30&offset=0"] },
  "/changes/:night": { View: Night, file: "Changes", asks: ["/nights/:night"] },
  "*": { View: NotFound, file: "NotFound", asks: [] },
};

/** What the frame around every page asks for (App.tsx). */
export const FRAME_ASKS: readonly string[] = ["/stats"];

const ROUTES = Object.keys(PAGES).map((path) => ({ path }));

/** The page at an address, as the router picks it. */
export function pageAt(pathname: string): Page {
  const route = matchRoutes(ROUTES, pathname)?.[0].route.path ?? "*";
  return PAGES[route];
}

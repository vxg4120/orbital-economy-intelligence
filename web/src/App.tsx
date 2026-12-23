import { lazy, Suspense, useEffect, useLayoutEffect, useState } from "react";
import { NavLink, Route, Routes, useLocation } from "react-router-dom";
import { getStats, MOCK } from "./api/client";
import { useApi } from "./hooks/useApi";
import { useRailScroll } from "./hooks/useRailScroll";
import { useRouteScroll } from "./hooks/useRouteScroll";
import { compact, fmtInt, fmtPct } from "./lib/format";
import { Colophon } from "./components/Colophon";
import { RouteMeta } from "./components/RouteMeta";
import { SourceBadge } from "./components/SourceBadge";
import { Loading } from "./components/States";
import { endTour, maybeAutoStartTour, startTour } from "./lib/tour";
import { revealFocus } from "./lib/revealFocus";
import { SITE_NAME } from "./seo";

// Code-split each view so the heavy chart dependency (recharts, Operators only)
// never inflates the initial bundle.
const Overview = lazy(() => import("./views/Overview").then((m) => ({ default: m.Overview })));
const Resolver = lazy(() => import("./views/Resolver").then((m) => ({ default: m.Resolver })));
const Conflicts = lazy(() => import("./views/Conflicts").then((m) => ({ default: m.Conflicts })));
const Operators = lazy(() => import("./views/Operators").then((m) => ({ default: m.Operators })));
const Buses = lazy(() => import("./views/Buses").then((m) => ({ default: m.Buses })));
const Reachability = lazy(() =>
  import("./views/Reachability").then((m) => ({ default: m.Reachability })),
);
const Review = lazy(() => import("./views/Review").then((m) => ({ default: m.Review })));
const ReviewCase = lazy(() => import("./views/ReviewCase").then((m) => ({ default: m.ReviewCase })));
const Starlink = lazy(() => import("./views/Starlink").then((m) => ({ default: m.Starlink })));
const Filings = lazy(() => import("./views/Filings").then((m) => ({ default: m.Filings })));
const Reentries = lazy(() => import("./views/Reentries").then((m) => ({ default: m.Reentries })));
const Changes = lazy(() => import("./views/Changes").then((m) => ({ default: m.Changes })));
const Night = lazy(() => import("./views/Changes").then((m) => ({ default: m.Night })));
const NotFound = lazy(() => import("./views/NotFound").then((m) => ({ default: m.NotFound })));

const NAV = [
  { to: "/", idx: "00", name: "Overview", end: true },
  { to: "/resolver", idx: "01", name: "Resolver", end: false },
  { to: "/conflicts", idx: "02", name: "Conflicts", end: false },
  { to: "/operators", idx: "03", name: "Operators", end: false },
  { to: "/review", idx: "04", name: "Review", end: false },
  { to: "/buses", idx: "05", name: "Buses", end: false },
  { to: "/reachability", idx: "06", name: "Reachability", end: false },
  { to: "/filings", idx: "07", name: "Filings", end: false },
  { to: "/starlink", idx: "08", name: "Starlink", end: false },
  { to: "/reentries", idx: "09", name: "Reentries", end: false },
  { to: "/changes", idx: "10", name: "Changes", end: false },
];

function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(id);
  }, []);
  const p = (x: number) => String(x).padStart(2, "0");
  const stamp = `${now.getUTCFullYear()}-${p(now.getUTCMonth() + 1)}-${p(now.getUTCDate())} ${p(
    now.getUTCHours(),
  )}:${p(now.getUTCMinutes())}:${p(now.getUTCSeconds())}`;
  return (
    <div className="topbar__clock">
      <span className="tele__k">{MOCK ? "mock · utc" : "live · utc"}</span>
      <span className="tele__v num">{stamp}</span>
    </div>
  );
}

function Telemetry() {
  const stats = useApi(() => getStats(), []);
  const s = stats.data;
  const conflictTotal = s ? s.conflicts.status + s.conflicts.decay + s.conflicts.stale_owners : null;
  const chip = (k: string, v: string, cls = "", title?: string) => (
    <div className="tele">
      <span className="tele__k">{k}</span>
      <span className={`tele__v ${cls}`} title={title}>
        {v}
      </span>
    </div>
  );
  // a count chip: compact on the bar, the exact figure on hover when compacting dropped any
  const count = (k: string, n: number | null | undefined, cls = "") => {
    if (n === null || n === undefined) return chip(k, "····", cls);
    const short = compact(n);
    return chip(k, short, cls, short === fmtInt(n) ? undefined : fmtInt(n));
  };
  return (
    <div className="topbar__tele">
      {count("objects", s?.satellites)}
      {count("operators", s?.operators)}
      {count("element sets", s?.gp_elements)}
      {chip(
        "owner known",
        s ? fmtPct(s.coverage.operator_pct) : "····",
        "is-signal",
        "Payloads in orbit that have a current owner on record",
      )}
      {count("conflicts", conflictTotal, "is-conflict")}
    </div>
  );
}

export default function App() {
  const location = useLocation();
  // ahead of useRouteScroll: an open tour holds the focus, and the new page's heading is to have it
  useLayoutEffect(() => endTour(), [location]);
  useRouteScroll();
  useEffect(() => maybeAutoStartTour(), []);
  useEffect(() => revealFocus(), []);

  const rail = useRailScroll();

  return (
    <div className="app">
      <RouteMeta />
      {/* the first stop of the keyboard: past the tour and every view, on every page */}
      <a
        className="skip"
        href="#main"
        onClick={(e) => {
          // the address stays as it is: "#main" in it would be one more step for Back
          e.preventDefault();
          document.getElementById("main")?.focus();
        }}
      >
        Skip to the content
      </a>
      <header className="topbar">
        <div className="topbar__brand">
          <span className="topbar__mark">
            <span className="dot" aria-hidden="true" />
            {SITE_NAME}
          </span>
          <span className="topbar__sub">Identity Graph · Read-only</span>
        </div>
        <Telemetry />
        <Clock />
        <button
          type="button"
          className="topbar__help"
          onClick={() => startTour()}
          title="Replay the intro tour"
          aria-label="Replay the intro tour"
        >
          <span className="topbar__help-ring" aria-hidden="true">
            ?
          </span>
          <span className="topbar__help-word" aria-hidden="true">
            Tour
          </span>
        </button>
      </header>

      <nav className="rail" aria-label="Views" ref={rail}>
        <div className="rail__nav" data-tour="nav">
          {NAV.map((n) => (
            <NavLink
              key={n.to}
              to={n.to}
              end={n.end}
              data-tour={n.to === "/resolver" ? "resolver" : undefined}
              className={({ isActive }) => `navlink${isActive ? " is-active" : ""}`}
            >
              <span className="navlink__idx num">{n.idx}</span>
              <span className="navlink__name">{n.name}</span>
            </NavLink>
          ))}
        </div>
        <div className="rail__foot">
          <span className="label">Provenance</span>
          <div className="srckey">
            <SourceBadge source="satcat" />
            <SourceBadge source="gcat" />
            <SourceBadge source="spacetrack" />
            <SourceBadge source="resolve" />
          </div>
          {MOCK ? <span className="hint">Fixtures — API offline</span> : null}
        </div>
      </nav>

      <main className="main" id="main" tabIndex={-1}>
        <Suspense fallback={<Loading label="Loading view" rows={8} />}>
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/resolver" element={<Resolver />} />
            <Route path="/resolver/:satelliteId" element={<Resolver />} />
            <Route path="/conflicts" element={<Conflicts />} />
            <Route path="/operators" element={<Operators />} />
            <Route path="/operators/:operatorId" element={<Operators />} />
            <Route path="/review" element={<Review />} />
            <Route path="/review/:caseId" element={<ReviewCase />} />
            <Route path="/buses" element={<Buses />} />
            <Route path="/buses/:slug" element={<Buses />} />
            <Route path="/reachability" element={<Reachability />} />
            <Route path="/filings" element={<Filings />} />
            <Route path="/starlink" element={<Starlink />} />
            <Route path="/reentries" element={<Reentries />} />
            <Route path="/changes" element={<Changes />} />
            <Route path="/changes/:night" element={<Night />} />
            <Route path="*" element={<NotFound />} />
          </Routes>
        </Suspense>
        <Colophon />
      </main>
    </div>
  );
}

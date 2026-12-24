import { Fragment, useEffect, useState } from "react";
import { getStats } from "../api/client";
import type { Stats } from "../api/types";
import { DASH } from "../lib/format";
import { SITE_NAME } from "../seo";

/** Where the data comes from, with the credit and licence each owner asks for. CelesTrak and GCAT
 *  as README.md states them ("Data sources and attribution"), SatNOGS as the Reachability page
 *  does; tests/test_orbital_pages_copy_claims.py fails if they drift. */
const SOURCES: { name: string; url: string; credit?: string }[] = [
  { name: "Space-Track", url: "https://www.space-track.org" },
  {
    name: "GCAT",
    url: "https://planet4589.org/space/gcat",
    credit: "Jonathan C. McDowell, CC-BY 4.0",
  },
  { name: "CelesTrak", url: "https://celestrak.org/" },
  { name: "FCC", url: "https://licensing.fcc.gov" },
  { name: "SatNOGS", url: "https://db.satnogs.org", credit: "CC BY-SA 4.0" },
];

/** The day of the newest successful catalog pull, as on the Overview. An API that does not send it
 *  yet leaves only the ledger, whose newest row may be a pull that failed or was skipped. */
function refreshedOn(s: Stats): string | null {
  if (s.as_of !== undefined) return s.as_of;
  const stamps = s.ingest_runs
    .map((r) => r.finished_at)
    .filter(Boolean)
    .sort();
  const newest = stamps[stamps.length - 1];
  return newest ? String(newest).slice(0, 10) : null;
}

/** Until the two are known, as wide as they will be: on a phone they decide where the lines break. */
const AHEAD = { version: "·.··", refreshed: "····-··-··" };

/** The plate's edge-notes: every view closes under a double rule with the record's
 *  provenance in one engraved line — methodology version, last good catalog pull, sources,
 *  correction channel. Replaces the idea of a footer with the idea of a colophon. */
export function Colophon() {
  const [line, setLine] = useState(AHEAD);

  useEffect(() => {
    let alive = true;
    getStats()
      .then((s) => {
        if (!alive) return;
        setLine({ version: s.bus_methodology ?? DASH, refreshed: refreshedOn(s) ?? DASH });
      })
      // the colophon is annotation, never an error surface
      .catch(() => void (alive && setLine({ version: DASH, refreshed: DASH })));
    return () => {
      alive = false;
    };
  }, []);

  return (
    <div className="colophon">
      <span>{SITE_NAME}</span>
      <span>
        {/* the document, as on the Buses page: the API's copy of it is for programs */}
        <a
          href="https://github.com/vxg4120/orbital-economy-intelligence/blob/main/docs/BUS_BENCHMARKS_METHODOLOGY.md"
          target="_blank"
          rel="noreferrer"
        >
          bus benchmark methodology
        </a>{" "}
        <span className="num">v{line.version}</span>
      </span>
      <span>
        refreshed <span className="num">{line.refreshed}</span>
      </span>
      <span>
        sources:{" "}
        {SOURCES.map((s, i) => (
          <Fragment key={s.name}>
            {i > 0 ? " · " : null}
            {/* on a touch screen the link is a box, and the line could break before its comma */}
            <span style={{ whiteSpace: "nowrap" }}>
              <a href={s.url} target="_blank" rel="noreferrer">
                {s.name}
              </a>
              {s.credit ? "," : null}
            </span>
            {s.credit ? ` ${s.credit}` : null}
          </Fragment>
        ))}
      </span>
      <span>
        corrections:{" "}
        <a
          href="https://github.com/vxg4120/orbital-economy-intelligence/issues"
          target="_blank"
          rel="noreferrer"
        >
          open an issue
        </a>
      </span>
    </div>
  );
}

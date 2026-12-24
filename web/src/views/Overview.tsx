import { Link } from "react-router-dom";
import {
  getAuditSummary,
  getChanges,
  getCongestion,
  getEnvironment,
  getStats,
  getStories,
  getUpcomingReentries,
} from "../api/client";
import type { Stats } from "../api/types";
import { useApi } from "../hooks/useApi";
import { fmtInt, fmtPct } from "../lib/format";
import { CONFLICT_TABS } from "../lib/conflicts";
import { dispatch, longDate, operatorName, shortDate } from "../lib/stories";
import { Panel } from "../components/Panel";
import { StatTile } from "../components/StatTile";
import { CoverageMeter } from "../components/CoverageMeter";
import { LedgerTable } from "../components/LedgerTable";
import { CongestionHeatmap } from "../components/CongestionHeatmap";
import { EnvironmentStrip } from "../components/EnvironmentStrip";
import { AuditStrip } from "../components/AuditStrip";
import {
  ComingDown,
  ConstellationRace,
  FleetShare,
  LatestLaunches,
  LaunchTempo,
  ReenteringSoon,
  WhatChanged,
  weatherLead,
} from "../components/Stories";
import { Async, Loading } from "../components/States";

export function Overview() {
  const stories = useApi(() => getStories(), []);
  const stats = useApi(() => getStats(), []);
  const audit = useApi(() => getAuditSummary(), []);
  const congestion = useApi(() => getCongestion(), []);
  const env = useApi(() => getEnvironment(60), []);
  const upcoming = useApi(() => getUpcomingReentries(), []);
  const changes = useApi(() => getChanges(), []);
  const s = stories.data;

  return (
    <div className="view fadein">
      <header className="vhead">
        <div>
          <h1 className="vhead__title">What&rsquo;s happening in orbit</h1>
          {s ? (
            <>
              <p className="dispatch">{dispatch(s).join(" ")}</p>
              <p className="dispatch__asof">
                As of <span className="num">{longDate(s.as_of)}, {s.as_of.slice(0, 4)}</span>,
                from the latest successful ingest.
              </p>
            </>
          ) : stories.loading ? (
            <Loading label="Reading the latest dispatch" rows={2} />
          ) : null}
        </div>
      </header>

      {/* as long as a screen, like the stories: the panels below would show for a second and go */}
      <Async state={stories} loadingLabel="Loading the stories" loadingRows={40}>
        {(st) => {
          const spacex = st.active_fleet.top[0];
          const a = st.attribution;
          return (
            <>
              <div className="grid grid--stats" data-tour="stats">
                <StatTile
                  lead
                  hero
                  label="Payloads launched"
                  n={st.last_30d.payloads_launched}
                  sub={
                    <>
                      in 30 days, on <span className="num">{fmtInt(st.last_30d.launches)}</span>{" "}
                      launches
                    </>
                  }
                />
                <StatTile
                  label="Payloads reentered"
                  n={st.last_30d.payloads_reentered}
                  sub={
                    <>
                      in 30 days, <span className="num">{fmtInt(st.reentries.starlink)}</span> of
                      them Starlink
                    </>
                  }
                />
                <StatTile
                  label="Active payloads"
                  n={st.active_fleet.total}
                  sub={
                    spacex ? (
                      <>
                        {operatorName(spacex.operator)} owns{" "}
                        <span className="num">{fmtPct(spacex.pct)}</span>
                      </>
                    ) : (
                      "latest status ACTIVE"
                    )
                  }
                />
                <StatTile
                  label="Awaiting attribution"
                  n={a.pending_payloads}
                  sub={
                    a.since ? (
                      <>
                        These are payloads launched since{" "}
                        <span className="num">{shortDate(a.since)}</span> that have only a country
                        or placeholder owner, or none yet.
                      </>
                    ) : (
                      "These are payloads that have only a country or placeholder owner, or none yet."
                    )
                  }
                />
              </div>

              <div className="grid grid--2 stories-row">
                <LaunchTempo s={st} />
                <FleetShare s={st} />
              </div>

              <ConstellationRace s={st} />

              <div className="grid grid--2 stories-row">
                <LatestLaunches s={st} />
                <ComingDown s={st} />
              </div>

              {/* left out until a catalog has been read, and while it fails to load */}
              {changes.data?.as_of ? <WhatChanged c={changes.data} /> : null}

              {/* Space-Track's weekly predictions; left out until the first weekly pull has
                  landed, and while they fail to load */}
              {upcoming.data?.pulled_at ? <ReenteringSoon r={upcoming.data} /> : null}
            </>
          );
        }}
      </Async>

      <Panel title="Space weather" meta="drag environment · 60 days">
        {s ? <p className="story__lead">{weatherLead(s, env.data)}</p> : null}
        <Async state={env} loadingLabel="Loading drag environment">
          {(e) => <EnvironmentStrip env={e} />}
        </Async>
        <p className="hint story__hint">
          Bars show the fleet-wide median one-day change in semi-major axis over consecutive-day
          LEO element pairs. Starlink satellites make up most of those pairs, and they adjust their
          orbits often, so the median follows Starlink&apos;s station keeping as well as the
          atmosphere, and a single bar is not proof that the atmosphere moved. Storm days on the
          NOAA G scale are tinted. Indices come from CelesTrak&apos;s consolidated space-weather
          data.
        </p>
      </Panel>

      <Async state={audit} loadingLabel="Loading audit">
        {(a) => <AuditStrip summary={a} />}
      </Async>

      <header className="underhood">
        <h2 className="underhood__title">Under the hood</h2>
        <p className="underhood__desc">
          A read-only window on the identity graph: one resolved object per physical satellite,
          stitched from SATCAT, GCAT and Space-Track decay messages. These are its coverage and the
          disagreements the resolver had to settle.
        </p>
      </header>

      <Async state={stats} loadingLabel="Loading telemetry" loadingRows={12}>
        {(s) => <UnderTheHood s={s} />}
      </Async>

      <Panel
        title="Orbital congestion"
        meta={<Link to="/operators">full field →</Link>}
      >
        <Async state={congestion} loadingLabel="Loading congestion field">
          {(c) => (
            <CongestionHeatmap bins={c.bins} fullest={c.fullest} maxAltKm={1250} cellW={12} cellH={8} />
          )}
        </Async>
        <p className="hint">
          Each shell counts the objects that have not reentered, by altitude and inclination, from
          the latest element set of each one. The element feed is mostly CelesTrak&apos;s list of
          active satellites, so debris and spent rocket bodies are almost entirely missing from it.
          The full field from 0 to 2000 km is on the <Link to="/operators">Operators</Link> view.
          Point at a shell, or tap it, to read its count.
        </p>
      </Panel>
    </div>
  );
}

/** The identity graph's own counters, coverage meters, conflicts and ingestion ledger. */
export function UnderTheHood({ s }: { s: Stats }) {
  const bothCatalogs = s.coverage.both_catalogs_pct;
  return (
    <>
      <div className="grid grid--stats">
        <StatTile
          lead
          label="Cataloged objects"
          n={s.satellites}
          sub={
            s.in_orbit_objects !== undefined ? (
              <>
                <span className="num">{fmtInt(s.in_orbit_objects)}</span> are still in orbit,
                including <span className="num">{fmtInt(s.on_orbit_payloads)}</span> payloads.
              </>
            ) : (
              <>
                on-orbit payloads <span className="num">{fmtInt(s.on_orbit_payloads)}</span>
              </>
            )
          }
        />
        <StatTile
          label="Operators"
          n={s.operators}
          sub="These are the owners on record, from companies and agencies to whole countries, and their parent companies."
        />
        <StatTile
          label="Element sets"
          n={s.gp_elements}
          sub="Every stored element set is counted, not only the latest per object."
        />
        <StatTile
          label="Merge events"
          n={s.merge_events}
          sub="Each one is an identifier link or a record merge, logged with the rule that made it."
        />
      </div>

      <div className="grid grid--2" data-tour="conflicts">
        <Panel title="Resolution coverage" meta="on-orbit payloads">
          <CoverageMeter
            label="Resolved current owner"
            pct={s.coverage.operator_pct}
            foot="Country-level and placeholder owners count as resolved."
          />
          <CoverageMeter
            label="Known status"
            pct={s.coverage.status_pct}
            foot="The status of the others is UNKNOWN."
          />
          {bothCatalogs !== undefined ? (
            <CoverageMeter
              label="Listed in both SATCAT and GCAT"
              pct={bothCatalogs}
              foot="The payloads missing from GCAT are mostly the newest launches."
            />
          ) : null}
        </Panel>

        <Panel title="Open conflicts" meta="disagreements are data">
          <div className="conflict-list">
            {CONFLICT_TABS.map((c) => (
              <Link key={c.key} to={`/conflicts?tab=${c.key}`} className="conflict-row">
                <span className="conflict-row__count num">{fmtInt(s.conflicts[c.statsKey])}</span>
                <span className="conflict-row__body">
                  <span className="conflict-row__label">{c.cardLabel}</span>
                  <span className="conflict-row__sub">{c.cardSub}</span>
                </span>
                <span className="conflict-row__arrow" aria-hidden="true">
                  →
                </span>
              </Link>
            ))}
          </div>
        </Panel>
      </div>

      <Panel
        title="Ingestion ledger"
        meta="Each row is the latest run for one source, endpoint and state, and the 20 most recent are shown."
        flush
      >
        <LedgerTable runs={s.ingest_runs} />
      </Panel>
    </>
  );
}

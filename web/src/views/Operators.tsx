import type { RefObject } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  Bar,
  BarChart,
  Cell as RCell,
  LabelList,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { getCongestion, getOperator, getOperators, getOperatorSatellites } from "../api/client";
import type {
  Acquisition,
  FleetSatellite,
  OperatorCongestion,
  OperatorDetail,
  OperatorRow,
  OperatorSort,
  OperatorsResponse,
} from "../api/types";
import { useApi } from "../hooks/useApi";
import { useListParams } from "../hooks/useListParams";
import { useOpenInStrip } from "../hooks/useRailScroll";
import { useRevealDetail } from "../hooks/useRevealDetail";
import { useSearchBox } from "../hooks/useSearchBox";
import { operatorTitle, useDocumentTitle } from "../seo";
import { fmtDate, fmtInt, fmtRangeEnd } from "../lib/format";
import { REGIME_ORDER, statusMeta } from "../lib/status";
import { decayDate, operatorName } from "../lib/stories";
import { Panel } from "../components/Panel";
import { StatTile } from "../components/StatTile";
import { Cell, DataTable, Pager, pastTheEnd, type Column, type SortSpec } from "../components/DataTable";
import { StatusBadge } from "../components/StatusBadge";
import { CongestionHeatmap } from "../components/CongestionHeatmap";
import { Async, EmptyState, ErrorState, Loading } from "../components/States";

const LEAGUE = {
  limit: 100,
  sorts: ["fleet", "active", "name"],
  naturalDir: (sort: OperatorSort) => (sort === "name" ? "asc" : "desc"),
} as const;

/** The open operator's fleet, under the league in the same address. */
const FLEET = {
  limit: 50,
  filters: {
    status: ["", "ACTIVE", "PARTIAL", "SPARE", "INACTIVE", "GRAVEYARD", "DECAYED", "UNKNOWN"],
  },
  prefix: "fleet_",
} as const;
type FleetStatus = (typeof FLEET.filters.status)[number];

const STATUS_FILL: Record<string, string> = {
  ACTIVE: "var(--st-active)",
  PARTIAL: "var(--st-partial)",
  SPARE: "var(--st-spare)",
  INACTIVE: "var(--st-inactive)",
  GRAVEYARD: "var(--st-graveyard)",
  DECAYED: "var(--st-decayed)",
  UNKNOWN: "var(--st-unknown)",
};
// regime is an ordinal (altitude-ordered) bucket -> one-hue ramp, one step up with altitude, and one
// more for AWAY (around the Moon, the Sun or at a Lagrange point).
// NO_ELEMENTS (objects in orbit lacking an element set) is off-ramp -> the hue of an unknown status,
// so the chart accounts for the whole fleet in orbit and its shares don't overstate the classified
// regimes.
const REGIME_FILL: Record<string, string> = {
  LEO: "var(--seq-3)",
  MEO: "var(--seq-4)",
  GEO: "var(--seq-5)",
  HEO: "var(--seq-6)",
  AWAY: "color-mix(in srgb, var(--seq-6) 50%, var(--ink))",
  NO_ELEMENTS: "var(--st-unknown)",
};
const REGIME_LABEL: Record<string, string> = {
  GEO: "GEO and above",
  AWAY: "Not around Earth",
  NO_ELEMENTS: "No element set",
};

/** The league in a sentence, null when there is nothing to say. A fleet counts every cataloged
    object an operator owns, reentered ones included, so it says how many still have one in orbit
    when the API reports it. Under a search the counts are of what it found, and only their number
    says something. */
export function leagueCount(data: OperatorsResponse, q = ""): string | null {
  if (q) {
    return `${fmtInt(data.total)} ${data.total === 1 ? "operator matches" : "operators match"} the search.`;
  }
  if (data.with_fleet === undefined) return null;
  const owners =
    `${fmtInt(data.with_fleet)} of ${fmtInt(data.total)} operators own at least one ` +
    "cataloged object";
  return data.with_on_orbit === undefined
    ? `${owners}.`
    : `${owners}, and ${fmtInt(data.with_on_orbit)} of them still have one in orbit.`;
}

/** An operator in the league. The name wraps: on one line the long ones took most of the table,
    and the counts beside them were out of sight. */
function LeagueName({ r }: { r: OperatorRow }) {
  const name = operatorName(r.canonical_name);
  return (
    <span className="op-name">
      <span className="mono-hi">{name}</span>
      {name === r.canonical_name ? null : (
        <span className="op-name__sub">cataloged as {r.canonical_name}</span>
      )}
      {r.matched_alias ? <span className="op-name__sub">also listed as {r.matched_alias}</span> : null}
      {r.parent_name ? (
        <span className="op-name__sub">part of {operatorName(r.parent_name)}</span>
      ) : null}
    </span>
  );
}

const LEAGUE_COLUMNS: Column<OperatorRow>[] = [
  { key: "sort:name", header: "Operator", sortable: true, render: (r) => <LeagueName r={r} /> },
  { key: "sort:fleet", header: "Fleet", num: true, sortable: true, render: (r) => fmtInt(r.fleet_total) },
  { key: "onorbit", header: "On-orbit", num: true, render: (r) => fmtInt(r.fleet_on_orbit) },
  { key: "sort:active", header: "Active", num: true, sortable: true, render: (r) => fmtInt(r.fleet_active) },
  { key: "country", header: "Country", render: (r) => <Cell>{r.country}</Cell> },
  {
    key: "class",
    header: "Class",
    render: (r) => r.operator_class ?? <span className="muted">owner code</span>,
  },
];

export function Operators() {
  const { operatorId } = useParams<{ operatorId: string }>();
  const navigate = useNavigate();

  const list = useListParams(LEAGUE);
  const { sort, offset, q } = list;
  const box = useSearchBox(q, list.search);
  // keep: a sort, page or search change dims the table in place instead of unmounting it with the
  // sort button or pager that was just activated. Each page carries the search it answered for, so
  // what is said about a kept page never describes the one that is still loading.
  const league = useApi(
    () => getOperators(LEAGUE.limit, offset, sort, q).then((d) => ({ ...d, q: q.trim() })),
    [sort, offset, q],
    { keep: true },
  );
  const congestion = useApi(() => getCongestion(), []);

  // A non-numeric param (e.g. /operators/foo) must not fire GET /api/operators/NaN; treat it as
  // "not found" (idNum null) rather than issuing a bad request.
  const parsed = operatorId ? Number(operatorId) : null;
  const idNum = parsed !== null && Number.isFinite(parsed) ? parsed : null;
  const detail = useApi<OperatorDetail | null>(
    () => (idNum !== null ? getOperator(idNum) : Promise.resolve(null)),
    [idNum],
  );
  const op = detail.data?.operator;
  useDocumentTitle(op ? operatorTitle(op.canonical_name, op.operator_class) : undefined);
  // on the operator's name, or on the word that there is no such operator
  const opened = useRevealDetail({ id: operatorId, ready: !league.loading && !detail.loading });

  const sortSpec: SortSpec = { key: `sort:${sort}`, dir: list.dir };

  return (
    <div className={`view fadein${idNum === null ? "" : " view--open"}`}>
      <header className="vhead">
        <div>
          <h1 className="vhead__title">Operators</h1>
          <p className="vhead__desc">
            Every operator in the catalogs, ranked by the size of its fleet. Select one to see its
            parent and its subsidiaries, all of its satellites, and the companies it bought.
          </p>
        </div>
      </header>

      <form
        className="searchbar"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          box.commit();
        }}
      >
        <span className="searchbar__prompt" aria-hidden="true">
          ⌕
        </span>
        <input
          ref={box.ref}
          type="search"
          enterKeyHint="search"
          placeholder="Search by name or code"
          value={box.draft}
          onChange={(e) => box.setDraft(e.target.value)}
          aria-label="Search operators"
          autoComplete="off"
          spellCheck={false}
        />
      </form>

      <Panel title="Operator league" meta={`sorted by ${sort}`} flush>
        {/* a search mostly finds a few: forty lines held for them would fall together */}
        <Async state={league} loadingLabel="Loading operators" loadingRows={q ? 10 : 40}>
          {(data) => (
            <>
              {/* with the rows, not in the panel's head: there it wrapped once the answer came, and
                  pushed the whole table down */}
              {data.total > 0 && leagueCount(data, data.q) ? (
                <p className="hint panel__lead">{leagueCount(data, data.q)}</p>
              ) : null}
              {data.total === 0 ? (
                <EmptyState
                  title={
                    <>
                      No operator matches <q className="state__q">{data.q}</q>
                    </>
                  }
                  message="The search covers every name and code the catalogs have for an operator."
                  action={
                    <button type="button" className="chip chip--clear" onClick={box.clear}>
                      clear search ✕
                    </button>
                  }
                />
              ) : pastTheEnd(data.rows.length, data.total) ? (
                // a page past the end: the list shrank since it was counted
                <EmptyState
                  title="Nothing on this page"
                  message="The list changed since it was counted. Go back a page."
                />
              ) : (
                <DataTable<OperatorRow>
                  columns={LEAGUE_COLUMNS}
                  rows={data.rows}
                  rowKey={(r) => r.operator_id}
                  onRowClick={(r) => navigate(list.href(`/operators/${r.operator_id}`))}
                  rowTo={(r) => list.href(`/operators/${r.operator_id}`)}
                  sort={sortSpec}
                  onSort={(key) => list.sortBy(key.replace("sort:", "") as OperatorSort)}
                  zebra
                  stickyFirst
                />
              )}
              {data.total > 0 ? (
                <Pager
                  offset={offset}
                  limit={LEAGUE.limit}
                  total={data.total}
                  shown={league.loading ? undefined : data.rows.length}
                  onOffset={list.setOffset}
                />
              ) : null}
            </>
          )}
        </Async>
      </Panel>

      {operatorId === undefined ? null : idNum === null ? (
        <div ref={opened}>
          <EmptyState title="Operator not found" message={`No operator with id “${operatorId}”.`} />
        </div>
      ) : detail.error ? (
        <div ref={opened}>
          <ErrorState message={detail.error} onRetry={detail.reload} />
        </div>
      ) : detail.loading && detail.data === null ? (
        <Loading label="Loading operator" />
      ) : detail.data ? (
        <OperatorDetailPanel detail={detail.data} heading={opened} href={list.href} />
      ) : null}

      <Panel title="Orbital congestion" meta="the full field, 0 to 2000 km">
        <Async state={congestion} loadingLabel="Loading congestion field">
          {(c) => <CongestionHeatmap bins={c.bins} fullest={c.fullest} maxAltKm={2000} />}
        </Async>
        <p className="hint">
          Each shell counts the objects that have not reentered, by altitude and inclination, from
          the latest element set of each one. Debris and spent rocket bodies are almost entirely
          missing from the element feed, which is mostly CelesTrak&apos;s list of active satellites.
        </p>
      </Panel>
    </div>
  );
}

export function OperatorDetailPanel({
  detail,
  heading,
  href = (path) => path,
}: {
  detail: OperatorDetail;
  /** the ref of useRevealDetail */
  heading?: RefObject<HTMLHeadingElement>;
  /** useListParams' href: a link to another operator keeps the league above as it is */
  href?: (path: string) => string;
}) {
  const o = detail.operator;
  const name = operatorName(o.canonical_name);
  const gone = o.fleet_total - o.fleet_on_orbit;
  // Nothing to count: the panels that would only say so are left out, and the fleet's own says it.
  const empty = o.fleet_total === 0;
  const statusData = Object.entries(detail.fleet_by_status).map(([key, value]) => ({
    key,
    label: statusMeta(key).label,
    value,
  }));
  // Ordered five regimes first, then any off-ramp bucket (e.g. NO_ELEMENTS) so the shares
  // sum over the true fleet in orbit rather than just the classified objects.
  const regimeNames = [
    ...REGIME_ORDER.filter((r) => r in detail.fleet_by_regime),
    ...Object.keys(detail.fleet_by_regime).filter((r) => !REGIME_ORDER.includes(r)),
  ];
  const regimeData = regimeNames.map((key) => ({
    key,
    label: REGIME_LABEL[key] ?? key,
    value: detail.fleet_by_regime[key],
  }));

  return (
    <div className="stack">
      <div className="idhead">
        <div className="op-id">
          <h2 ref={heading} className="idhead__name">
            {name}
          </h2>
          {name === o.canonical_name ? null : (
            <p className="op-id__catalog">cataloged as {o.canonical_name}</p>
          )}
          <div className="idhead__badges">
            {o.country ? <span className="badge">{o.country}</span> : null}
            <span className="badge">{o.operator_class ?? "owner code"}</span>
            <span className="hint">operator #{o.operator_id}</span>
          </div>
          {o.operator_class === null ? (
            <p className="hint">
              This is an owner code from SATCAT, which usually stands for a country. The objects under
              it could not be matched to an operator.
            </p>
          ) : null}
        </div>
        <div className="hierarchy">
          <Relatives label="Part of" arrow="↑" of={detail.parents} href={href} />
          <Relatives label="Subsidiaries" arrow="↓" of={detail.children} href={href} />
        </div>
      </div>

      <div className="grid fleet-tiles">
        <StatTile
          label="Fleet"
          value={fmtInt(o.fleet_total)}
          sub={o.operator_class === null ? "cataloged objects under this code" : "cataloged objects in its name"}
          lead
        />
        <StatTile
          label="On orbit"
          value={fmtInt(o.fleet_on_orbit)}
          sub={
            gone > 0 ? `${fmtInt(gone)} counted as decayed` : undefined
          }
        />
        <StatTile label="Active" value={fmtInt(o.fleet_active)} sub="by their latest status" />
      </div>

      {empty ? null : (
        <div className="grid grid--2">
          <Panel title="Fleet by status" meta="the whole fleet">
            {statusData.length === 0 ? (
              <EmptyState title="No fleet data" />
            ) : (
              <MiniBar name="Fleet by status" data={statusData} fills={STATUS_FILL} />
            )}
          </Panel>
          <Panel title="Fleet by regime" meta="what is still in orbit">
            {regimeData.length === 0 ? (
              <EmptyState title="Nothing in orbit" />
            ) : (
              <>
                <MiniBar name="Fleet by regime" data={regimeData} fills={REGIME_FILL} />
                <p className="hint">
                  Four simplified classes: LEO stays under 2,000 km, and MEO lies between that and
                  GEO. HEO crosses 2,000 km or is strongly elliptical. GEO includes everything above
                  it, where retired satellites are left.
                </p>
              </>
            )}
          </Panel>
        </div>
      )}

      {detail.congestion === undefined || empty ? null : (
        <Panel title="Congestion exposure" meta="shared altitude and inclination shells">
          {detail.congestion === null ? (
            <EmptyState
              title="None of its objects is in the congestion field"
              message="The field holds the latest element set of each object that has not reentered, and each of its objects has either reentered or has no element set on record."
            />
          ) : (
            <CongestionExposure c={detail.congestion} href={href} />
          )}
        </Panel>
      )}

      <Panel
        title="Acquisition history"
        meta="Only curated mergers and acquisitions are listed."
        flush
      >
        {detail.acquisitions.length === 0 ? (
          <EmptyState
            title="No curated merger or acquisition on record"
            message={
              detail.parents.length > 0 || detail.children.length > 0
                ? "The links above show how these organizations are related, but they do not record whether a link began as an acquisition."
                : undefined
            }
          />
        ) : (
          <div className="table-wrap">
            <table className="dtable">
              <thead>
                <tr>
                  <th>Deal</th>
                  <th>From</th>
                  <th>To</th>
                </tr>
              </thead>
              <tbody>
                {detail.acquisitions.map((a, i) => (
                  <tr key={i}>
                    <td className="mono-hi">{deal(a, o.canonical_name)}</td>
                    <td className="num">{fmtDate(a.valid_from)}</td>
                    <td className="num">{fmtRangeEnd(a.valid_to)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      {detail.partner_in && detail.partner_in.total > 0 ? (
        <Panel title="Joint satellites" meta={`a partner in ${fmtInt(detail.partner_in.total)}`} flush>
          <p className="hint panel__lead">
            The catalogs name {name} beside another owner. These count in the owner&apos;s fleet, not
            in the numbers above.
          </p>
          <ul className="results">
            {detail.partner_in.rows.map((s) => (
              <li key={s.satellite_id}>
                <Link className="result-row" to={`/resolver/${s.satellite_id}`}>
                  <span className="result-row__name">{s.canonical_name}</span>
                  <span className="result-row__meta">
                    {[
                      s.norad_id === null ? "no NORAD id" : `NORAD ${s.norad_id}`,
                      s.owner_name ? `owned by ${operatorName(s.owner_name)}` : null,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </span>
                  <StatusBadge status={s.canonical_status} />
                </Link>
              </li>
            ))}
          </ul>
          {detail.partner_in.total > detail.partner_in.rows.length ? (
            <p className="hint panel__lead">
              And {fmtInt(detail.partner_in.total - detail.partner_in.rows.length)} more.
            </p>
          ) : null}
        </Panel>
      ) : null}

      <Panel title="Fleet" meta="newest launch first" flush>
        {statusData.length === 0 ? (
          <EmptyState title="No satellites" message="No object is on record in its name." />
        ) : (
          <FleetList operatorId={o.operator_id} byStatus={detail.fleet_by_status} />
        )}
      </Panel>
    </div>
  );
}

/** The organizations it belongs to, or that belong to it. Few operators have any. */
function Relatives({
  label,
  arrow,
  of,
  href,
}: {
  label: string;
  arrow: string;
  of: OperatorDetail["parents"];
  href: (path: string) => string;
}) {
  if (of.length === 0) return null;
  return (
    <div className="hierarchy__col">
      <span className="label">{label}</span>
      {of.map((r) => (
        <Link key={r.operator_id} to={href(`/operators/${r.operator_id}`)} className="op-chip">
          {arrow} {operatorName(r.canonical_name)}
        </Link>
      ))}
    </div>
  );
}

/** A deal as this page's operator saw it: the API names both sides, and one of them is it. */
function deal(a: Acquisition, self: string): string {
  const merged = a.relationship === "merged_into";
  if (a.child === self) return `${merged ? "Merged into" : "Bought by"} ${operatorName(a.parent ?? null)}`;
  const other = operatorName(a.child ?? null);
  return merged ? `${other} merged into it` : `Bought ${other}`;
}

/** Every object the operator owns, by status. The page and the status are in the address, so the
    way back from a satellite leads to the same place. */
function FleetList({ operatorId, byStatus }: { operatorId: number; byStatus: Record<string, number> }) {
  const list = useListParams(FLEET);
  const { offset } = list;
  const { status } = list.filters;
  const fleet = useApi(
    () => getOperatorSatellites(operatorId, status, FLEET.limit, offset),
    [operatorId, status, offset],
    { keep: true, keepKey: `${operatorId} ${status}` },
  );
  // all of it, then the statuses in the order of the chart, and the one in the address even where
  // the fleet has none of it
  const all = Object.values(byStatus).reduce((a, b) => a + b, 0);
  const tabs = [["", all], ...Object.entries(byStatus)] as [FleetStatus, number][];
  if (!tabs.some(([key]) => key === status)) tabs.push([status, 0]);
  const strip = useOpenInStrip<HTMLDivElement>(".tab.is-active", status);

  return (
    <>
      <div className="tabs" ref={strip}>
        {tabs.map(([key, n]) => (
          <button
            key={key}
            type="button"
            className={`tab${status === key ? " is-active" : ""}`}
            aria-pressed={status === key}
            onClick={() => list.set({ filters: { status: key } })}
          >
            {key === "" ? "All" : statusMeta(key).label}
            <span className="tab__count num">{fmtInt(n)}</span>
          </button>
        ))}
      </div>
      <Async state={fleet} loadingLabel="Loading the fleet" loadingRows={10}>
        {(data) => (
          <>
            {data.total === 0 ? (
              <EmptyState title="No object with this status" />
            ) : pastTheEnd(data.rows.length, data.total) ? (
              // a page past the end: the list shrank since it was counted
              <EmptyState
                title="Nothing on this page"
                message="The list changed since it was counted. Go back a page."
              />
            ) : (
              // a new page is a new list, so it starts at its top and not where the last one was left
              <ul key={offset} className="results fleet-list">
                {data.rows.map((s) => (
                  <li key={s.satellite_id}>
                    <Link className="result-row" to={`/resolver/${s.satellite_id}`}>
                      <span className="result-row__name">{s.canonical_name}</span>
                      <span className="result-row__meta">{fleetFacts(s)}</span>
                      <StatusBadge status={s.canonical_status} />
                    </Link>
                  </li>
                ))}
              </ul>
            )}
            {data.total > 0 ? (
              <Pager
                offset={offset}
                limit={FLEET.limit}
                total={data.total}
                shown={fleet.loading ? undefined : data.rows.length}
                onOffset={list.setOffset}
              />
            ) : null}
          </>
        )}
      </Async>
    </>
  );
}

/** The line under an object's name. Most of a fleet is payloads, so only the rest says what it is.
    A decay date is called no more than that: a lander on the Moon has one, and a satellite that broke
    up and whose wreck is still in orbit. */
function fleetFacts(s: FleetSatellite): string {
  return [
    s.norad_id === null ? "no NORAD id" : `NORAD ${s.norad_id}`,
    s.object_type === "PAYLOAD" || s.object_type === "UNKNOWN"
      ? null
      : s.object_type.toLowerCase().replace("_", " "),
    s.launch_date ? `launched ${fmtDate(s.launch_date)}` : null,
    s.canonical_status === "DECAYED" && s.decay_date ? `decay date ${decayDate(s)}` : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

/** Rounds non-negative values to whole units that add up to `target`: each is floored, and
    the units left over go to the largest remainders, never to a value that is 0. */
function largestRemainder(values: number[], target: number): number[] {
  const units = values.map(Math.floor);
  let spare = target - units.reduce((a, b) => a + b, 0);
  const byRemainder = values
    .map((_, i) => i)
    .filter((i) => values[i] > 0)
    .sort((i, j) => values[j] - units[j] - (values[i] - units[i]) || i - j);
  for (const i of byRemainder) {
    if (spare <= 0) break;
    units[i] += 1;
    spare -= 1;
  }
  return units;
}

/** The split of the average a reader sees: its own part, the other operators' part and the
    part with no owner on record, rounded by largest remainder so that the parts shown add up to
    the whole shown and a part that is truly 0 never gets a unit. The total is shown in whole
    numbers from 10 up (and always for a lone object, whose counts are exact) and to one decimal
    below. Below 1 a tenth of an object is too coarse to split, so the parts are given as
    proportions of the total, in tenths ("4 in 10 of them its own"). `full` is what the parts add
    up to: the total, or 10 for proportions. */
export function shareParts(c: OperatorCongestion): {
  total: number;
  full: number;
  own: number;
  others: number;
  unattributed: number;
  proportional: boolean;
  /** The total as shown. */
  totalText: string;
  /** Rounds and floors a value to the precision of an average shown. */
  round: (n: number) => number;
  floor: (n: number) => number;
  /** Formats a part. */
  text: (n: number) => string;
} {
  const n = c.neighbours_per_satellite;
  const raw = [
    c.own_per_satellite,
    c.others_per_satellite - c.unattributed_per_satellite,
    c.unattributed_per_satellite,
  ].map((v) => (v > 1e-9 ? v : 0));
  const whole = c.fleet_in_field === 1 || Math.round(n * 10) / 10 >= 10;
  const scale = whole ? 1 : 10;
  const total = Math.round(n * scale) / scale;
  const proportional = !whole && total > 0 && total < 1;
  const units = proportional
    ? largestRemainder(raw.map((v) => (v / n) * 10), 10)
    : largestRemainder(raw.map((v) => v * scale), Math.round(n * scale));
  const [own, others, unattributed] = proportional ? units : units.map((u) => u / scale);
  return {
    total: proportional ? total : units.reduce((a, b) => a + b, 0) / scale,
    full: proportional ? 10 : units.reduce((a, b) => a + b, 0) / scale,
    own,
    others,
    unattributed,
    proportional,
    totalText: whole ? fmtInt(total) : total.toFixed(1),
    round: (v: number) => Math.round(v * scale) / scale,
    floor: (v: number) => Math.floor(v * scale + 1e-9) / scale,
    text: (v: number) => (proportional ? `${v} in 10` : whole ? fmtInt(v) : v.toFixed(1)),
  };
}

function listed(parts: string[]): string {
  return parts.length === 1
    ? parts[0]
    : `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`;
}

/** The panel's sentences, separated from the markup so the wording is testable. "All" and
    "none" are said only of a part that is truly 0, not of one that rounds to 0. */
export function congestionSentences(c: OperatorCongestion): {
  where: string;
  share: string;
  main: string;
} {
  const alone = c.fleet_in_field === 1;
  const objects = alone ? "1 of its objects is" : `${fmtInt(c.fleet_in_field)} of its objects are`;
  const shells = c.shells === 1 ? "1 shell" : `${fmtInt(c.shells)} shells`;
  const where = `${objects} in the field, in ${shells} of 50 km by 5 degrees.`;

  let share: string;
  const p = shareParts(c);
  if (c.neighbours_per_satellite <= 1e-9) {
    share = alone ? "It has its shell to itself." : "Each one has its shell to itself.";
  } else if (alone) {
    // One object: the counts are exact, and none of the others can be its own.
    const other = p.others === 1 ? "1 belonging to another operator" : `${fmtInt(p.others)} belonging to other operators`;
    if (p.total === 1) {
      share = `It shares its shell with 1 other tracked object, which ${
        p.others === 1 ? "belongs to another operator" : "has no owner on record"
      }.`;
    } else {
      const parts =
        p.unattributed === 0
          ? "all of them belonging to other operators"
          : p.others === 0
            ? "all of them with no owner on record"
            : `${other} and ${fmtInt(p.unattributed)} with no owner on record`;
      share = `It shares its shell with ${fmtInt(p.total)} other tracked objects, ${parts}.`;
    }
  } else if (p.total === 0) {
    // Below 0.05 on average, fewer than 1 in 20 of its objects can share a shell at all.
    share = "Fewer than 1 in 20 of them shares its shell with another tracked object.";
  } else {
    // A part that takes the whole is "all" only when the other two are truly 0, and "nearly
    // all" otherwise, never "10 in 10" or a number equal to the total.
    const labels = ["its own", "belonging to other operators", "with no owner on record"];
    const raw = [
      c.own_per_satellite,
      c.others_per_satellite - c.unattributed_per_satellite,
      c.unattributed_per_satellite,
    ];
    const whole = [p.own, p.others, p.unattributed].findIndex((v) => v === p.full);
    const parts =
      whole >= 0
        ? [
            `${raw.every((v, i) => i === whole || v <= 1e-9) ? "all" : "nearly all"} of them ${labels[whole]}`,
          ]
        : [
            p.own > 0
              ? `${p.text(p.own)} of them its own`
              : c.own_per_satellite > 1e-9
                ? "almost none of them its own"
                : "none of them its own",
            ...(p.others > 0 ? [`${p.text(p.others)} belonging to other operators`] : []),
            ...(p.unattributed > 0 ? [`${p.text(p.unattributed)} with no owner on record`] : []),
          ];
    share = `Each one shares its shell with about ${p.totalText} other tracked objects on average, ${listed(parts)}.`;
  }

  const b = c.main_shell;
  const shell =
    `from ${fmtInt(b.alt_km_from)} to ${fmtInt(b.alt_km_to)} km at ` +
    `${b.inc_deg_from} to ${b.inc_deg_to} degrees of inclination`;
  const rest = b.objects - b.operator_objects;
  const withRest = `${fmtInt(rest)} ${rest === 1 ? "other object" : "other objects"}`;
  // The shell is picked by the most of its own objects and then by the most objects in all, so
  // among shells tied on the first count the one picked is the most crowded of them.
  const crowded = (of: string) =>
    b.tied_crowded_shells > 1 ? `One of the most crowded of ${of} is` : `The most crowded of ${of} is`;
  let main: string;
  if (alone) {
    main =
      `Its shell is ${shell}, ` +
      (rest === 0 ? "and it has the shell to itself." : `and it shares that shell with ${withRest}.`);
  } else if (b.operator_objects === 1 && rest === 0) {
    // Every object alone in its shell: the split already says so, and no shell stands out.
    main = "";
  } else if (b.operator_objects === 1) {
    main =
      `No shell holds more than one of its objects. ${crowded("its shells")} ${shell}, ` +
      (rest === 0
        ? "where its object has the shell to itself."
        : `where its object shares the shell with ${withRest}.`);
  } else {
    const lead =
      b.tied_shells > 1
        ? `${fmtInt(b.tied_shells)} shells each hold ${fmtInt(b.operator_objects)} of its objects, and none holds more. ${crowded("them")} ${shell}, where `
        : `The shell holding the most of its objects is ${shell}, where `;
    main =
      lead +
      `${fmtInt(b.operator_objects)} of its objects ` +
      (rest === 0 ? "have the shell to themselves." : `share the shell with ${withRest}.`);
  }
  return { where, share, main };
}

/** The other operators named under the split, each with its share at the precision of an
    average shown: only when the split shows the other operators a part, and only those whose
    share does not round to 0. Rounded shares that would add up to more than that part are
    rounded down instead, which never exceeds it and keeps equal shares equal. Below a total of
    1 the split is in proportions, and the names are given without numbers. */
export function namedNeighbours(
  c: OperatorCongestion,
): { operator_id: number; canonical_name: string; shown: string | null }[] {
  const p = shareParts(c);
  if (p.others === 0) return [];
  const named = (shown: (v: number) => string | null, keep: (v: number) => boolean) =>
    c.top_neighbours
      .filter((n) => keep(n.per_satellite))
      .map((n) => ({ operator_id: n.operator_id, canonical_name: n.canonical_name, shown: shown(n.per_satellite) }));
  if (p.proportional) return named(() => null, (v) => v > 1e-9);
  const rounded = c.top_neighbours.map((n) => p.round(n.per_satellite));
  const fit = rounded.reduce((a, b) => a + b, 0) <= p.others + 1e-9 ? p.round : p.floor;
  return named((v) => p.text(fit(v)), (v) => fit(v) > 0);
}

function CongestionExposure({ c, href }: { c: OperatorCongestion; href: (path: string) => string }) {
  const s = congestionSentences(c);
  const top = namedNeighbours(c);
  return (
    <div className="stack">
      <p className="story__lead">
        {s.where} {s.share}
      </p>
      {top.length > 0 ? (
        <p>
          Of those belonging to other operators, the largest{" "}
          {top.length === 1 ? "number comes" : "numbers come"} from{" "}
          {top.map((n, i) => (
            <span key={n.operator_id}>
              {i === 0 ? "" : i === top.length - 1 ? " and " : ", "}
              <Link to={href(`/operators/${n.operator_id}`)}>{operatorName(n.canonical_name)}</Link>
              {n.shown === null ? null : (
                <>
                  {" "}(<span className="num">{n.shown}</span>
                  {i === 0 ? " per object" : ""})
                </>
              )}
            </span>
          ))}
          .
        </p>
      ) : null}
      {s.main ? <p>{s.main}</p> : null}
      <p className="hint">
        A shell is a band 50 km deep and 5 degrees of inclination wide that circles the whole
        Earth, so two objects in one shell can be on opposite sides of the planet: this measures
        density, not collision risk. The field is the latest element set of each object that has
        not reentered, mostly CelesTrak&apos;s list of active satellites, so debris and spent
        rocket bodies are almost entirely missing from it.
      </p>
    </div>
  );
}

interface BarDatum {
  key: string;
  label: string;
  value: number;
}

function MiniBar({ name, data, fills }: { name: string; data: BarDatum[]; fills: Record<string, string> }) {
  const total = data.reduce((acc, d) => acc + d.value, 0);
  // to a screen reader the chart is one picture, and its name reads the numbers out
  const numbers = data.map((d) => `${d.label} ${fmtInt(d.value)}`).join(", ");
  return (
    <div className="minibar-wrap" role="img" aria-label={`${name}: ${numbers}.`}>
      <ResponsiveContainer width="100%" height="100%">
        {/* the right margin is the room for the number at the end of the longest bar */}
        <BarChart layout="vertical" data={data} margin={{ top: 2, right: 56, bottom: 2, left: 6 }} barCategoryGap={6}>
          <XAxis type="number" hide />
          <YAxis
            type="category"
            dataKey="label"
            width={96}
            tickLine={false}
            axisLine={false}
            // a style with its unit, because recharts measures a label by that and breaks one it
            // takes for too wide
            tick={{ style: { fontSize: "10px" } }}
          />
          <Tooltip
            cursor={{ fill: "var(--signal-wash)" }}
            content={({ active, payload }) => {
              if (!active || !payload || payload.length === 0) return null;
              const d = payload[0].payload as BarDatum;
              const pct = total > 0 ? ((d.value / total) * 100).toFixed(1) : "0.0";
              return (
                <div className="hm-tip" style={{ position: "static" }}>
                  <div>
                    <span className="hm-tip__k">{d.label} </span>
                    <span className="hm-tip__v">{fmtInt(d.value)} objects</span>
                  </div>
                  <div>
                    <span className="hm-tip__k">share </span>
                    <span className="hm-tip__v">{pct}%</span>
                  </div>
                </div>
              );
            }}
          />
          <Bar dataKey="value" radius={[0, 3, 3, 0]} maxBarSize={16} isAnimationActive={false}>
            {data.map((d) => (
              <RCell key={d.key} fill={fills[d.key] ?? "var(--st-unknown)"} />
            ))}
            <LabelList dataKey="value" position="right" offset={6} formatter={fmtInt} className="minibar__val" />
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

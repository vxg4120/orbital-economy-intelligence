import { Link } from "react-router-dom";
import { getUpcomingReentries } from "../api/client";
import type { UpcomingReentries, UpcomingReentry } from "../api/types";
import { useApi } from "../hooks/useApi";
import { useListParams } from "../hooks/useListParams";
import { fmtDateTime, fmtInt } from "../lib/format";
import {
  countedFrom,
  coveredThrough,
  isStarlink,
  issuedLine,
  kindOf,
  KINDS,
  staleLine,
  weekDates,
  weekOf,
  weekWord,
  type ReentryKind,
} from "../lib/reentries";
import { longDate, operatorName, plural, shortDate } from "../lib/stories";
import { DataTable, type Column } from "../components/DataTable";
import { Panel } from "../components/Panel";
import { Async, EmptyState } from "../components/States";
import { soonLead } from "../components/Stories";

/** What the address holds, the defaults first. The set is a few hundred rows, all on one page. */
const LIST = {
  limit: 1000,
  filters: {
    type: ["all", "payload", "rocket_body", "debris", "unknown"],
    starlink: ["show", "hide"],
  },
} as const;

export function Reentries() {
  const set = useApi(() => getUpcomingReentries(), []);
  const r = set.data;
  return (
    <div className="view fadein">
      <header className="vhead">
        <div>
          <h1 className="vhead__title">Predicted reentries</h1>
          <p className="vhead__desc">
            The satellites, rocket bodies and pieces of debris in Space-Track&rsquo;s 60-day
            reentry predictions, week by week, each with its owner and a link to its record.
          </p>
        </div>
      </header>
      <Panel
        title="Week by week"
        meta={r && r.pulled_at ? `${longDate(countedFrom(r))} to ${longDate(coveredThrough(r))}` : undefined}
        flush
      >
        <Async state={set} loadingLabel="Loading predictions" loadingRows={10}>
          {(data) => <Predictions r={data} />}
        </Async>
      </Panel>
    </div>
  );
}

function Predictions({ r }: { r: UpcomingReentries }) {
  const { filters, set } = useListParams(LIST);
  const today = countedFrom(r);
  const stale = staleLine(r);
  // the lead also covers a set that has not been pulled yet and one without a row to show
  if (r.rows.length === 0)
    return (
      <EmptyState
        title={r.pulled_at === null ? "No predictions yet" : "Nothing to list"}
        message={stale ? `${soonLead(r)} ${stale}` : soonLead(r)}
      />
    );

  const wanted = (x: UpcomingReentry) => filters.starlink === "show" || !isStarlink(x);
  const count = (kind: ReentryKind | "all") =>
    r.rows.filter((x) => wanted(x) && (kind === "all" || kindOf(x) === kind)).length;
  const rows = r.rows
    .filter((x) => wanted(x) && (filters.type === "all" || kindOf(x) === filters.type))
    // the API sends the payloads first; within a day they still come first here
    .sort((a, b) => a.predicted_date.localeCompare(b.predicted_date));
  // a type the set holds nothing of has no button, unless the address asks for it
  const kinds = (Object.keys(KINDS) as ReentryKind[]).filter(
    (k) => k === filters.type || r.rows.some((x) => kindOf(x) === k),
  );

  return (
    <div className="reentries">
      <div className="reentries__intro">
        <p className="story__lead">{soonLead(r)}</p>
        <p className="hint">{issuedLine(r)} Starlink is matched by name.</p>
        {stale ? <p className="hint audit-warn">{stale}</p> : null}
      </div>
      <div className="reentries__filters">
        <div className="tabs tabs--sub" role="group" aria-label="Type of object">
          {(["all", ...kinds] as const).map((kind) => (
            <button
              key={kind}
              type="button"
              className={`tab${filters.type === kind ? " is-active" : ""}`}
              aria-pressed={filters.type === kind}
              onClick={() => set({ filters: { type: kind } })}
            >
              {kind === "all" ? "All" : KINDS[kind].many}
              <span className="tab__count num">{fmtInt(count(kind))}</span>
            </button>
          ))}
        </div>
        <div className="tabs tabs--sub" role="group" aria-label="Starlink satellites">
          {LIST.filters.starlink.map((choice) => (
            <button
              key={choice}
              type="button"
              className={`tab${filters.starlink === choice ? " is-active" : ""}`}
              aria-pressed={filters.starlink === choice}
              onClick={() => set({ filters: { starlink: choice } })}
            >
              {choice === "show" ? "With Starlink" : "Without Starlink"}
            </button>
          ))}
        </div>
      </div>
      {rows.length === 0 ? (
        <EmptyState
          title="Nothing matches"
          message={
            filters.type === "all"
              ? "Everything in this set is a Starlink satellite."
              : `None of the ${plural(r.rows.length, "object")} fits this choice. Choose another type${
                  filters.starlink === "hide" ? " or include Starlink" : ""
                }.`
          }
        />
      ) : (
        <DataTable<UpcomingReentry>
          columns={COLUMNS}
          rows={rows}
          rowKey={(x) => x.norad_id}
          stickyFirst
          groups={{
            key: (x) => weekOf(x.predicted_date),
            heading: (week) => {
              const monday = weekOf(week[0].predicted_date);
              const word = weekWord(monday, today);
              return (
                <>
                  {word ? `${word}, ` : ""}
                  {weekDates(monday, today)} <span className="muted">· {plural(week.length, "object")}</span>
                </>
              );
            },
          }}
        />
      )}
      <div className="pager">
        <span className="num" role="status">
          {rows.length < r.rows.length ? `${fmtInt(rows.length)} of ` : rows.length > 1 ? "all " : ""}
          {plural(r.rows.length, "object")}
        </span>
      </div>
    </div>
  );
}

const COLUMNS: Column<UpcomingReentry>[] = [
  {
    key: "name",
    header: "Object",
    render: (x) => {
      const name = x.name ?? `NORAD ${x.norad_id}`;
      return x.satellite_id === null ? name : <Link to={`/resolver/${x.satellite_id}`}>{name}</Link>;
    },
  },
  {
    key: "date",
    header: "Predicted",
    render: (x) => <span className="num mono-hi">{shortDate(x.predicted_date)}</span>,
  },
  { key: "type", header: "Type", render: (x) => KINDS[kindOf(x)].one },
  {
    key: "owner",
    header: "Owner",
    render: (x) => (
      <span className="reentries__owner">
        <Owner x={x} />
      </span>
    ),
  },
  { key: "norad", header: "NORAD", num: true, render: (x) => x.norad_id },
  {
    key: "issued",
    header: "Issued",
    render: (x) =>
      x.msg_epoch === null ? (
        <span className="muted">not on record</span>
      ) : (
        <span className="num" title={fmtDateTime(x.msg_epoch)}>
          {shortDate(x.msg_epoch)}
        </span>
      ),
  },
];

/** An API from before this page sends the owner's name without its id, and then it is no link. */
function Owner({ x }: { x: UpcomingReentry }) {
  if (x.satellite_id === null) return <span className="muted">not in the catalog graph yet</span>;
  const name = operatorName(x.owner);
  if (x.owner === null) return <span className="muted">{name}</span>;
  return x.owner_id ? <Link to={`/operators/${x.owner_id}`}>{name}</Link> : <>{name}</>;
}

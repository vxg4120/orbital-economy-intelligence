import { Fragment } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import {
  getConflictsDecay,
  getConflictsStale,
  getConflictsStatus,
  getStats,
} from "../api/client";
import type {
  DecayConflictRow,
  Paginated,
  StaleOwnerRow,
  StatusConflictRow,
} from "../api/types";
import { useApi } from "../hooks/useApi";
import { useListParams } from "../hooks/useListParams";
import { useOpenInStrip } from "../hooks/useRailScroll";
import { fmtDate, fmtInt } from "../lib/format";
import { CONFLICT_TABS, type ConflictTab } from "../lib/conflicts";
import { Panel } from "../components/Panel";
import { Cell, DataTable, Pager, pastTheEnd, type Column } from "../components/DataTable";
import { StatusBadge } from "../components/StatusBadge";
import { Async, EmptyState } from "../components/States";

const LIST = { limit: 50, filters: { tab: CONFLICT_TABS.map((t) => t.key) } };

/** One page of a tab's list, tagged with the tab it answers for (see the useApi below). */
type ConflictPage = Paginated<StatusConflictRow | DecayConflictRow | StaleOwnerRow> & {
  tab: ConflictTab;
};

export function Conflicts() {
  const navigate = useNavigate();
  const list = useListParams(LIST);
  const tab = list.filters.tab;
  // The page every tab was left on, so a tab change returns to it. The address has room for the
  // open tab's page alone; the others are kept in the history entry, which Back and a reload
  // bring back with the address.
  const pages: Partial<Record<ConflictTab, number>> = {
    ...useLocation().state?.pages,
    [tab]: list.page,
  };

  const stats = useApi(() => getStats(), []);
  // keep: a page change dims the table in place instead of unmounting it with the pager;
  // keyed by the tab, so a tab change shows the loader, not the old tab's rows under new headers.
  // Each page still carries the tab it answers for: the columns and the pager below read
  // data.tab, so a kept page is never paired with another tab's columns, not even for the render
  // between the tab change and the hook dropping it.
  const page = useApi<ConflictPage>(
    () => {
      const rows: Promise<Paginated<StatusConflictRow | DecayConflictRow | StaleOwnerRow>> =
        tab === "status"
          ? getConflictsStatus(LIST.limit, list.offset)
          : tab === "decay"
            ? getConflictsDecay(LIST.limit, list.offset)
            : getConflictsStale(LIST.limit, list.offset);
      return rows.then((d) => ({ ...d, tab }));
    },
    [tab, list.offset],
    { keep: true, keepKey: tab },
  );

  const card = (r: { satellite_id: number }) => `/resolver/${r.satellite_id}`;
  const counts = stats.data?.conflicts;
  // the counts make the tabs wider when they arrive
  const strip = useOpenInStrip<HTMLDivElement>(".tab.is-active", `${tab} ${counts !== undefined}`);

  return (
    <div className="view fadein">
      <header className="vhead">
        <div>
          <h1 className="vhead__title">Conflicts</h1>
          <p className="vhead__desc">
            Where the catalogs contradict each other about one object. Every row opens that object
            in the resolver, where you can read what each source says about it.
          </p>
        </div>
      </header>

      <Panel title="Cross-source conflicts" flush>
        <div className="tabs" ref={strip}>
          {CONFLICT_TABS.map((t) => {
            const count = counts?.[t.statsKey];
            return (
              <button
                key={t.key}
                type="button"
                className={`tab${tab === t.key ? " is-active" : ""}`}
                aria-pressed={tab === t.key}
                onClick={() =>
                  list.set({ filters: { tab: t.key }, page: pages[t.key] }, { state: { pages } })
                }
              >
                {t.tabLabel}
                {count !== undefined ? <span className="tab__count num">{fmtInt(count)}</span> : null}
              </button>
            );
          })}
        </div>

        <p className="conflict-headline">
          {CONFLICT_TABS.find((t) => t.key === tab)?.headline}
        </p>

        <Async state={page} loadingLabel="Loading conflicts" loadingRows={10}>
          {(data) => (
            <>
              {pastTheEnd(data.rows.length, data.total) ? (
                // a page past the end: the list shrank since it was counted
                <EmptyState
                  title="Nothing on this page"
                  message="The list changed since it was counted. Go back a page."
                />
              ) : data.tab === "status" ? (
                <DataTable<StatusConflictRow>
                  columns={STATUS_COLS}
                  rows={data.rows as StatusConflictRow[]}
                  rowKey={(r) => r.satellite_id}
                  onRowClick={(r) => navigate(card(r))}
                  rowTo={card}
                />
              ) : data.tab === "decay" ? (
                <DataTable<DecayConflictRow>
                  columns={DECAY_COLS}
                  rows={data.rows as DecayConflictRow[]}
                  rowKey={(r) => r.satellite_id}
                  onRowClick={(r) => navigate(card(r))}
                  rowTo={card}
                />
              ) : (
                <DataTable<StaleOwnerRow>
                  columns={STALE_COLS}
                  rows={data.rows as StaleOwnerRow[]}
                  rowKey={(r) => r.satellite_id}
                  onRowClick={(r) => navigate(card(r))}
                  rowTo={card}
                />
              )}
              <Pager
                offset={((pages[data.tab] ?? 1) - 1) * LIST.limit}
                limit={LIST.limit}
                total={data.total}
                shown={page.loading ? undefined : data.rows.length}
                onOffset={list.setOffset}
              />
            </>
          )}
        </Async>
      </Panel>
    </div>
  );
}

const noradCell = (norad: number | null) => (
  <span className="num mono-hi">
    <Cell>{norad}</Cell>
  </span>
);

const nameCell = (name: string) => <span className="wrap-name mono-hi">{name}</span>;

const STATUS_COLS: Column<StatusConflictRow>[] = [
  { key: "norad", header: "NORAD", num: true, render: (r) => noradCell(r.norad_id) },
  { key: "name", header: "Object", render: (r) => nameCell(r.canonical_name) },
  { key: "satcat", header: "SATCAT", render: (r) => <StatusBadge status={r.satcat_status} /> },
  { key: "gcat", header: "GCAT", render: (r) => <StatusBadge status={r.gcat_status} /> },
];

const DECAY_COLS: Column<DecayConflictRow>[] = [
  { key: "norad", header: "NORAD", num: true, render: (r) => noradCell(r.norad_id) },
  { key: "name", header: "Object", render: (r) => nameCell(r.canonical_name) },
  {
    key: "dates",
    header: "Sources and dates",
    render: (r) => (
      <span className="wrap-cell">
        {r.sources_and_dates.split("; ").map((claim, i, all) => (
          <Fragment key={claim}>
            {i > 0 ? " " : null}
            <span>{i < all.length - 1 ? `${claim};` : claim}</span>
          </Fragment>
        ))}
      </span>
    ),
  },
];

const STALE_COLS: Column<StaleOwnerRow>[] = [
  { key: "norad", header: "NORAD", num: true, render: (r) => noradCell(r.norad_id) },
  { key: "name", header: "Object", render: (r) => nameCell(r.canonical_name) },
  { key: "catalog", header: "Catalog owner", render: (r) => r.catalog_owner },
  { key: "resolved", header: "Resolves to", render: (r) => <span className="mono-hi">{r.resolved_operator}</span> },
  {
    key: "acq",
    header: "Acquired by",
    render: (r) => (
      <span>
        <span className="acq-arrow">⤳</span> <span className="mono-hi">{r.acquired_by}</span>
      </span>
    ),
  },
  { key: "date", header: "On", num: true, render: (r) => <span className="num">{fmtDate(r.acquisition_date)}</span> },
];

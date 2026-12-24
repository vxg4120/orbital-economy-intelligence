import { useLayoutEffect, useRef, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { fmtInt } from "../lib/format";
import { underTopBar } from "../lib/topBar";

export interface Column<Row> {
  key: string;
  header: string;
  /** The sort button's tooltip; defaults to "Sort by <header>", so an abbreviated header
      spells itself out here. */
  title?: string;
  num?: boolean;
  sortable?: boolean;
  render: (row: Row) => ReactNode;
}

export interface SortSpec {
  key: string;
  dir: "asc" | "desc";
}

/** Rows under headings of their own. The rows that share a heading must follow each other. */
export interface RowGroups<Row> {
  key: (row: Row) => string;
  heading: (rows: Row[]) => ReactNode;
}

interface DataTableProps<Row> {
  columns: Column<Row>[];
  rows: Row[];
  rowKey: (row: Row) => string | number;
  onRowClick?: (row: Row) => void;
  /** The address that onRowClick opens. The row's name, its first cell that holds no number, is
      then a real link to it, for a new tab and for copying the address. The row stays the
      keyboard's one stop. */
  rowTo?: (row: Row) => string;
  sort?: SortSpec;
  onSort?: (key: string) => void;
  zebra?: boolean;
  /** Pin the first column while the rest scrolls sideways (phones only, see theme.css). */
  stickyFirst?: boolean;
  groups?: RowGroups<Row>;
}

/** Cut the rows where their group changes; a table without groups is one run. */
function runs<Row>(rows: Row[], groups?: RowGroups<Row>): { key: string; rows: Row[] }[] {
  if (!groups) return [{ key: "", rows }];
  const out: { key: string; rows: Row[] }[] = [];
  for (const row of rows) {
    const key = groups.key(row);
    const last = out[out.length - 1];
    if (last?.key === key) last.rows.push(row);
    else out.push({ key, rows: [row] });
  }
  return out;
}

/** Dense hairline table. Numeric columns are right-aligned tabular. When
    onRowClick is set the whole row is a keyboard-reachable deep link. */
export function DataTable<Row>({
  columns,
  rows,
  rowKey,
  onRowClick,
  rowTo,
  sort,
  onSort,
  zebra,
  stickyFirst,
  groups,
}: DataTableProps<Row>) {
  const named = columns.findIndex((c) => !c.num);
  return (
    <div className={`table-wrap${stickyFirst ? " table-wrap--sticky-first" : ""}`}>
      <table className={`dtable${zebra ? " dtable--zebra" : ""}`}>
        <thead>
          <tr>
            {columns.map((c) => {
              const active = sort?.key === c.key;
              const sortable = c.sortable && onSort;
              return (
                <th
                  key={c.key}
                  className={`${c.num ? "is-num" : ""}${sortable ? " is-sortable" : ""}`}
                  aria-sort={active ? (sort!.dir === "asc" ? "ascending" : "descending") : undefined}
                >
                  {sortable ? (
                    // a real button, so the sort is reachable from the keyboard; it inherits
                    // the header's type and fills the cell (the th drops its padding for it)
                    <button
                      type="button"
                      className="sort-btn"
                      onClick={() => onSort(c.key)}
                      title={c.title ?? `Sort by ${c.header}`}
                    >
                      {c.header}
                      {active ? (
                        <span className="sort-caret" aria-hidden="true">
                          {sort!.dir === "asc" ? "▲" : "▼"}
                        </span>
                      ) : (
                        // a dim ↕ on every other sortable column, so it is clear they sort too
                        <span className="sort-caret is-idle" aria-hidden="true">
                          ↕
                        </span>
                      )}
                    </button>
                  ) : (
                    c.header
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        {runs(rows, groups).map((run) => (
          <tbody key={run.key}>
            {groups ? (
              <tr className="dtable__group">
                <th colSpan={columns.length} scope="rowgroup">
                  <span>{groups.heading(run.rows)}</span>
                </th>
              </tr>
            ) : null}
            {run.rows.map((row) => {
              const clickable = Boolean(onRowClick);
              return (
                // Keep the native row semantics (role="row") so screen readers still
                // associate cells with their column headers; the row stays clickable and
                // Enter/Space-activatable via tabIndex + onKeyDown, no role override.
                <tr
                  key={rowKey(row)}
                  className={clickable ? "is-link" : undefined}
                  onClick={onRowClick ? () => onRowClick(row) : undefined}
                  tabIndex={clickable ? 0 : undefined}
                  onKeyDown={
                    onRowClick
                      ? (e) => {
                          // a key on a link or control inside the row (a receipt link) is that
                          // control's own activation, not the row's
                          if (e.target !== e.currentTarget) return;
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            onRowClick(row);
                          }
                        }
                      : undefined
                  }
                >
                  {columns.map((c, i) => (
                    <td key={c.key} className={c.num ? "is-num" : undefined}>
                      {rowTo && i === named ? (
                        // kept from the row, which would open the page here as well as in the new tab
                        <Link
                          className="dtable__to"
                          to={rowTo(row)}
                          tabIndex={-1}
                          onClick={(e) => e.stopPropagation()}
                        >
                          {c.render(row)}
                        </Link>
                      ) : (
                        c.render(row)
                      )}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        ))}
      </table>
    </div>
  );
}

/** A page past the end: the list shrank since it was counted, so there is no range to print
    and nothing further to page to. Shared by the pager and the views' empty-page branch. */
export function pastTheEnd(shown: number, total: number): boolean {
  return shown === 0 && total > 0;
}

/** A right-aligned pager for LIMIT/OFFSET endpoints. At either end the button goes inert with
    aria-disabled, not `disabled`: Chromium blurs a control the moment it is disabled, so the
    Prev just pressed to reach page one (or the Next that lands on the last page) would drop the
    keyboard focus to the body as the page arrives.

    A page that is turned to begins at its first row, when that is above the screen. The window
    stayed where it was, under the last row, so a reader saw the end of the next page first. Back
    returns to where the reader was (useRouteScroll). */
export function Pager({
  offset,
  limit,
  total,
  shown,
  onOffset,
}: {
  offset: number;
  limit: number;
  total: number;
  /** Rows on this page, when known: the range then ends where the page really ends. */
  shown?: number;
  onOffset: (next: number) => void;
}) {
  // as far as is known: an address can name a page past the end, and it says so while it loads too
  const rows = offset >= total ? 0 : (shown ?? limit);
  const from = total === 0 ? 0 : offset + 1;
  const to = Math.min(offset + rows, total);
  const empty = pastTheEnd(rows, total);
  const canPrev = offset > 0;
  // nothing lies past a page that is already past the end
  const canNext = offset + limit < total && rows !== 0;

  const bar = useRef<HTMLDivElement>(null);
  const turned = useRef(false);
  const turnTo = (next: number) => {
    turned.current = true;
    onOffset(next);
  };
  useLayoutEffect(() => {
    if (!turned.current) return;
    turned.current = false;
    const list = bar.current!.closest(".panel")?.querySelector(".table-wrap, .results, .case-list");
    if (list && list.getBoundingClientRect().top < underTopBar()) list.scrollIntoView();
  }, [offset]);

  return (
    <div className="pager" ref={bar}>
      {/* a status region: a screen reader hears the new range when a page lands (the dimmed
          reload itself is silent) */}
      <span className="num" role="status">
        {empty
          ? `nothing on this page · ${fmtInt(total)} total`
          : `${fmtInt(from)}–${fmtInt(to)} of ${fmtInt(total)}`}
      </span>
      <span className="pager__spacer" />
      <button
        className="btn"
        aria-disabled={!canPrev || undefined}
        onClick={() => {
          // a page number out of an old link can lie far past the end: back is then the last page
          // that has rows, not another empty one
          const last = Math.floor((total - 1) / limit) * limit;
          if (canPrev) turnTo(Math.max(0, Math.min(offset - limit, last)));
        }}
      >
        ‹ Prev
      </button>
      <button
        className="btn"
        aria-disabled={!canNext || undefined}
        onClick={() => {
          if (canNext) turnTo(offset + limit);
        }}
      >
        Next ›
      </button>
    </div>
  );
}

/** Renders a nullable numeric/text cell as em-dash when absent. */
export function Cell({ children }: { children: ReactNode }) {
  if (children === null || children === undefined || children === "") {
    return <span className="dash">—</span>;
  }
  return <>{children}</>;
}

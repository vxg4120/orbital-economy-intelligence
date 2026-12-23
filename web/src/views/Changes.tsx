import { Link, useNavigate, useParams } from "react-router-dom";
import { CHANGES_FEED, getNight, getNights } from "../api/client";
import type { NightInNumbers, NightResponse } from "../api/types";
import { useApi } from "../hooks/useApi";
import { useListParams } from "../hooks/useListParams";
import { fmtInt } from "../lib/format";
import { fullDate, longDate, monthYear, shortDate } from "../lib/stories";
import { nightTitle, useDocumentTitle } from "../seo";
import { DataTable, Pager, pastTheEnd, type Column } from "../components/DataTable";
import { Panel } from "../components/Panel";
import { Async, EmptyState } from "../components/States";
import { ChangeLists, changedLead, readBefore } from "../components/Stories";
import { NotFound } from "./NotFound";

const LIST = { limit: 30 } as const;

/** The nights the graph build kept (api/nights.py), one line each. */
export function Changes() {
  const navigate = useNavigate();
  const { offset, setOffset } = useListParams(LIST);
  const nights = useApi(() => getNights(LIST.limit, offset), [offset], { keep: true });
  const to = (n: NightInNumbers) => `/changes/${n.as_of}`;
  return (
    <div className="view fadein nightlist">
      <header className="vhead">
        <div>
          <h1 className="vhead__title">What changed, night by night</h1>
          <p className="vhead__desc">
            SATCAT, GCAT and Space-Track&rsquo;s decay messages are read once a day. Each line is one
            of those nights and says how many objects no catalog listed before, how many got another
            name or status, and how many came down or broke up.
          </p>
        </div>
      </header>
      <Panel title="Nights" meta={CHANGES_FEED ? <a href={CHANGES_FEED}>Atom feed</a> : undefined} flush>
        <Async state={nights} loadingLabel="Loading the nights" loadingRows={10}>
          {({ rows, total }) =>
            total === 0 ? (
              <EmptyState
                title="No night yet"
                message="The first one is kept when the catalogs have been read the next time."
              />
            ) : (
              <>
                {pastTheEnd(rows.length, total) ? (
                  <EmptyState title="Nothing on this page" message="The list ends before it." />
                ) : (
                  <DataTable<NightInNumbers>
                    columns={COLUMNS}
                    rows={rows}
                    rowKey={(n) => n.as_of}
                    rowTo={to}
                    onRowClick={(n) => navigate(to(n))}
                    groups={{
                      key: (n) => n.as_of.slice(0, 7),
                      heading: ([first]) => monthYear(first.as_of),
                    }}
                  />
                )}
                <Pager
                  offset={offset}
                  limit={LIST.limit}
                  total={total}
                  shown={rows.length}
                  onOffset={setOffset}
                />
              </>
            )
          }
        </Async>
      </Panel>
    </div>
  );
}

const count = (key: "cataloged" | "renamed" | "status" | "reentered", header: string) => ({
  key,
  header,
  num: true,
  render: (n: NightInNumbers) =>
    n[key] === 0 ? <span className="muted">0</span> : <span className="mono-hi">{fmtInt(n[key])}</span>,
});

const COLUMNS: Column<NightInNumbers>[] = [
  {
    key: "night",
    header: "Night",
    render: (n) => (
      <>
        {shortDate(n.as_of)}
        {n.since ? (
          <span className="name-note muted">
            <span className="name-note__dot"> · </span>
            since {shortDate(n.since)}
          </span>
        ) : null}
      </>
    ),
  },
  count("cataloged", "New objects"),
  count("renamed", "New names"),
  count("status", "New status"),
  count("reentered", "Down or broken up"),
];

/** A day as the site writes it. An address with anything else names no page. */
function isDay(text: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) return false;
  const day = new Date(`${text}T00:00:00Z`);
  return !Number.isNaN(day.getTime()) && day.toISOString().startsWith(text);
}

/** One of them, with every object. */
export function Night() {
  const { night = "" } = useParams();
  return isDay(night) ? <NightOf day={night} /> : <NotFound />;
}

function NightOf({ day }: { day: string }) {
  const night = useApi(() => getNight(day), [day]);
  useDocumentTitle(nightTitle(day));
  const c = night.data;
  const before = c && readBefore(c);
  return (
    <div className="view fadein">
      <header className="vhead">
        <div>
          <h1 className="vhead__title">What changed on {fullDate(day)}</h1>
          {c ? (
            <p className="vhead__desc">
              {changedLead(c)}
              {before ? ` The read before was on ${longDate(before, day)}.` : ""}
            </p>
          ) : null}
        </div>
        <Beside c={c} />
      </header>
      {/^404 /.test(night.error ?? "") ? (
        <EmptyState
          title="No night on that day"
          message="The catalogs were not read then, or this site did not keep its nights yet."
        />
      ) : (
        <Panel title="Every object">
          <Async state={night} loadingLabel="Loading the night" loadingRows={10}>
            {(data) => <ChangeLists c={data} open={20} />}
          </Async>
        </Panel>
      )}
    </div>
  );
}

/** The way to the nights beside this one, and back to the list. */
function Beside({ c }: { c: NightResponse | null }) {
  const other = (day: string) => longDate(day, c?.as_of);
  return (
    <nav className="nights" aria-label="Nights">
      {c?.earlier ? (
        <Link to={`/changes/${c.earlier}`} rel="prev">
          ‹ {other(c.earlier)}
        </Link>
      ) : null}
      <Link to="/changes">Every night</Link>
      {c?.later ? (
        <Link to={`/changes/${c.later}`} rel="next">
          {other(c.later)} ›
        </Link>
      ) : null}
    </nav>
  );
}

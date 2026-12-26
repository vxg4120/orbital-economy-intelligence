import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  getBus,
  getBusHistory,
  getBusMethodology,
  getBusProvenance,
  getBuses,
} from "../api/client";
import type {
  BusDetail,
  BusesResponse,
  BusGroup,
  BusMethodology,
  BusReceiptRow,
  BusRow,
  BusSnapshot,
} from "../api/types";
import { useApi } from "../hooks/useApi";
import { useListParams, writeList } from "../hooks/useListParams";
import { useRevealDetail } from "../hooks/useRevealDetail";
import { useSearchBox } from "../hooks/useSearchBox";
import { busTitle, isUnnamed, useDocumentTitle } from "../seo";
import { fmtDate, fmtInt, fmtNum, fmtPct } from "../lib/format";
import { naturalDir } from "../lib/busSort";
import { plural } from "../lib/stories";
import { Panel } from "../components/Panel";
import { Cell, DataTable, Pager, pastTheEnd, type Column, type SortSpec } from "../components/DataTable";
import { Name } from "../components/Name";
import { StatTile } from "../components/StatTile";
import { CoverageMeter } from "../components/CoverageMeter";
import { MoreButton } from "../components/MoreButton";
import { ScrollList } from "../components/ScrollList";
import { StatusBadge } from "../components/StatusBadge";
import { Async, EmptyState, ErrorState, Loading } from "../components/States";

/** A snapshot metric as a number, or null when the snapshot never carried it (an older
    methodology): Number(undefined) is NaN and would have rendered "NaN%". */
function metricNum(v: number | string | null | undefined): number | null {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return Number.isNaN(n) ? null : n;
}

const LIMIT = 50;
const MIN_N_OPTIONS = ["1", "5", "25", "100"] as const;

/** What the leaderboard's address holds, the defaults first (useListParams). `kind` picks the
    board, and says which kind an open cohort's slug is. */
const BOARD = {
  limit: LIMIT,
  sorts: [
    "fleet", "on_orbit", "tto", "sk_share", "station_keeping", "decayed_share", "lifetime",
    "compliance", "coverage", "name",
  ],
  naturalDir,
  reversible: true,
  filters: { kind: ["manufacturer", "bus"], min: ["5", "1", "25", "100"] },
} as const;

/** Why no cohort has a disposal rate (methodology 5.6). */
const NO_DISPOSAL_VERDICT =
  "No disposal verdict before July 2031: a satellite is judged once five years have passed since it was last seen active, and the status history here starts in July 2026";

/** Where a cohort's page has the satellites behind its numbers. */
const RECEIPTS = "#receipts";

/** "n of m observed" caption for a behavior metric, so no number hides its denominator. */
function nOf(n: number, of: number): string {
  return `n ${fmtInt(n)} of ${fmtInt(of)}`;
}

export function Buses() {
  const { slug } = useParams<{ slug: string }>();
  const [search] = useSearchParams();
  const navigate = useNavigate();

  const list = useListParams(BOARD);
  const { sort, dir, offset, q } = list;
  const group: BusGroup = list.filters.kind;
  const box = useSearchBox(q, list.search);

  // While searching, drop the cohort floor to 1 so small or young fleets are findable.
  const searching = q.trim() !== "";
  const minN = Number(list.filters.min);
  const effMinN = searching ? 1 : minN;

  // keep: a sort, page, floor or search change dims the board in place instead of unmounting it;
  // keyed by the group, so the other leaderboard opens with the loader, not this one's rows
  const board = useApi(
    () => getBuses(group, sort, effMinN, LIMIT, offset, searching ? q : undefined, dir).then((d) => ({ ...d, q: q.trim() })),
    [group, sort, dir, effMinN, offset, q],
    { keep: true, keepKey: group },
  );
  const methodology = useApi(() => getBusMethodology(), []);

  // an address without a kind (a link from the filings), or with one that there is not, opens
  // whichever kind the slug names
  const kind = search.get("kind") === group ? group : undefined;
  const asked = `${kind}/${slug}`;
  const detail = useApi<(BusDetail & { asked: string }) | null>(
    async () => (slug ? { ...(await getBus(slug, kind)), asked } : null),
    [slug, kind],
  );
  // right after a pick it is still the cohort before, for one render
  const open = detail.data?.asked === asked ? detail.data : null;
  useDocumentTitle(open ? busTitle(open.benchmark.name, open.kind) : undefined);

  const sortSpec: SortSpec = { key: `sort:${sort}`, dir };
  const onSort = (key: string) => list.sortBy(key.replace("sort:", "") as typeof sort);
  // The other board, from its first page in its natural order. An open cohort belongs to the board
  // it was picked from (its slug may name nothing on the other), so it closes; Back opens it again.
  const boardOf = (g: BusGroup, of = q) => {
    const filters = { ...list.filters, kind: g };
    const at = writeList({ page: 1, sort: "fleet", dir: "desc", q: of, filters }, BOARD).toString();
    return at ? `/buses?${at}` : "/buses";
  };
  const pickGroup = (g: BusGroup) => {
    if (g !== group) navigate(boardOf(g));
  };

  // The columns read the group from the board itself (BusesResponse.group), not from the toggle,
  // so the header, the sub-label and the receipt links always describe the rows they sit on
  // (the hook drops the kept rows when the group changes; this covers the render in between).
  const columnsFor = (g: BusGroup): Column<BusRow>[] => [
    {
      key: "sort:name",
      header: g === "manufacturer" ? "Manufacturer" : "Bus model",
      sortable: true,
      render: (r) => (
        <span>
          <span className="mono-hi">{r.name}</span>
          {r.found_as ? (
            <span className="name-note muted">
              <span className="name-note__dot"> · </span>
              {r.found_as}
            </span>
          ) : null}
          {g === "manufacturer" && r.manufacturer_country ? (
            <span className="name-note muted">
              <span className="name-note__dot"> · </span>
              {r.manufacturer_country}
            </span>
          ) : null}
          {g === "bus" && r.primary_manufacturer ? (
            <span className="name-note muted">
              <span className="name-note__dot"> · </span>
              {r.primary_manufacturer}
            </span>
          ) : null}
        </span>
      ),
    },
    {
      key: "sort:fleet",
      header: "Fleet",
      num: true,
      sortable: true,
      render: (r) => (
        <Link
          className="receipt-link"
          to={list.href(`/buses/${r.slug}`, { kind: g }) + RECEIPTS}
          onClick={(e) => e.stopPropagation()}
          title="The satellites behind this number"
        >
          {fmtInt(r.fleet_total)}
        </Link>
      ),
    },
    { key: "sort:on_orbit", header: "On-orbit", num: true, sortable: true, render: (r) => fmtInt(r.fleet_on_orbit) },
    {
      key: "sort:tto",
      header: "TTO days",
      title: "Sort by median time to operational (days from launch, over satellites tracked since launch)",
      num: true,
      sortable: true,
      render: (r) => <Cell>{r.median_days_to_operational !== null ? fmtNum(r.median_days_to_operational, 0) : null}</Cell>,
    },
    {
      key: "sort:sk_share",
      header: "SK share",
      title: "Sort by station-keeping share",
      num: true,
      sortable: true,
      render: (r) => <Cell>{r.station_keeping_share_pct !== null ? fmtPct(r.station_keeping_share_pct) : null}</Cell>,
    },
    {
      key: "sort:station_keeping",
      header: "SK p50 km",
      title: "Sort by station-keeping tightness, cohort median km",
      num: true,
      sortable: true,
      render: (r) => <Cell>{r.p50_station_keeping_km !== null ? fmtNum(r.p50_station_keeping_km, 3) : null}</Cell>,
    },
    {
      key: "sort:decayed_share",
      header: "Decayed",
      num: true,
      sortable: true,
      render: (r) => <Cell>{r.decayed_share_pct !== null ? fmtPct(r.decayed_share_pct) : null}</Cell>,
    },
    {
      key: "sort:lifetime",
      header: "Life yrs",
      num: true,
      sortable: true,
      render: (r) => <Cell>{r.median_lifetime_years !== null ? fmtNum(r.median_lifetime_years, 1) : null}</Cell>,
    },
    {
      // Post-mission disposal, the 5-year rule (methodology 5.6). A dash for every cohort until
      // July 2031; the title says why, and reports n once there is one, which the definition
      // promises for every metric.
      key: "sort:compliance",
      header: "PMD 5y",
      title: "Sort by post-mission disposal (from low Earth orbit within 5 years of last seen active)",
      num: true,
      sortable: true,
      render: (r) => (
        <span
          title={
            r.disposal_n > 0
              ? `n ${fmtInt(r.disposal_n)} retired satellites last seen active at least 5 years ago`
              : NO_DISPOSAL_VERDICT
          }
        >
          <Cell>{r.disposal_compliance_pct !== null ? fmtPct(r.disposal_compliance_pct) : null}</Cell>
        </span>
      ),
    },
    {
      key: "sort:coverage",
      header: "GP cov",
      title: "Sort by GP coverage",
      num: true,
      sortable: true,
      render: (r) => <Cell>{r.gp_coverage_pct !== null ? fmtPct(r.gp_coverage_pct) : null}</Cell>,
    },
  ];

  return (
    <div className={`view fadein${slug ? " view--open" : ""}`}>
      {slug && !detail.error ? (
        // the page is about that one, and its board follows below it
        <BusPage
          detail={open}
          slug={slug}
          name={board.data?.rows.find((r) => r.slug === slug)?.name}
          kind={group}
          board={list.href("/buses")}
        />
      ) : (
        <>
          <header className="vhead">
            <div>
              <h1 className="vhead__title">Bus benchmarks</h1>
              <p className="vhead__desc">
                An independent, provenance-tracked scoreboard for spacecraft platforms: fleet,
                time-to-operational, station-keeping, lifetime and disposal, per manufacturer and
                per bus model. Behavior metrics come from GP element history; each cohort's detail
                page reports the n behind every one of them, and the methodology below states every
                definition and caveat.
              </p>
            </div>
          </header>
          {detail.error ? <ErrorState main message={detail.error} onRetry={detail.reload} /> : null}
        </>
      )}

      <Panel
        title="Leaderboard"
        meta={
          <>
            {methodology.data ? `methodology v${methodology.data.version} · ` : ""}
            {searching ? "search matches all cohort sizes" : `cohort n ≥ ${minN}`}
          </>
        }
        flush
      >
        <div className="review-filters">
          <div className="tabs tabs--sub">
            <button
              type="button"
              className={`tab${group === "manufacturer" ? " is-active" : ""}`}
              aria-pressed={group === "manufacturer"}
              onClick={() => pickGroup("manufacturer")}
            >
              Manufacturers
            </button>
            <button
              type="button"
              className={`tab${group === "bus" ? " is-active" : ""}`}
              aria-pressed={group === "bus"}
              onClick={() => pickGroup("bus")}
            >
              Bus models
            </button>
          </div>
          <form
            className="searchbar searchbar--inline"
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
              name="q"
              enterKeyHint="search"
              value={box.draft}
              onChange={(e) => box.setDraft(e.target.value)}
              placeholder={group === "manufacturer" ? "Search manufacturers (e.g. Apex, Airbus)" : "Search bus models (e.g. Aries, LEOStar)"}
              aria-label={group === "manufacturer" ? "Search manufacturers" : "Search bus models"}
              autoComplete="off"
              spellCheck={false}
            />
          </form>
          <div className="tabs tabs--sub" role="group" aria-label="Minimum cohort size">
            {MIN_N_OPTIONS.map((n) => (
              <button
                key={n}
                type="button"
                className={`tab${list.filters.min === n ? " is-active" : ""}`}
                aria-pressed={list.filters.min === n}
                disabled={searching}
                title={searching ? "Search matches all cohort sizes" : undefined}
                onClick={() => list.set({ filters: { min: n } })}
              >
                n≥{n}
              </button>
            ))}
          </div>
        </div>
        <Async state={board} loadingLabel="Loading leaderboard" loadingRows={searching ? 10 : 40}>
          {(data) => (
            <>
              {/* the pager says how many there are, and goes with the last row */}
              <p className="sr-only" role="status">
                {data.total === 0 ? noneFound(data) : null}
              </p>
              {pastTheEnd(data.rows.length, data.total) ? (
                // a page past the end: the board shrank since it was counted
                <EmptyState
                  title="Nothing on this page"
                  message="The list changed since it was counted. Go back a page."
                />
              ) : data.rows.length === 0 ? (
                // a search or a floor that nothing clears: say so instead of a header-only table
                <EmptyState
                  title={noneFound(data)}
                  message={
                    !data.q ? (
                      "Lower the cohort floor to see smaller fleets."
                    ) : data.elsewhere?.total ? (
                      <Link to={boardOf(data.elsewhere.group, data.q)}>
                        {data.elsewhere.group === "bus"
                          ? plural(data.elsewhere.total, "bus model does", "bus models do")
                          : plural(data.elsewhere.total, "manufacturer does", "manufacturers do")}
                      </Link>
                    ) : (
                      "Try a part of the name, or clear the search."
                    )
                  }
                />
              ) : (
                <DataTable<BusRow>
                  columns={columnsFor(data.group)}
                  rows={data.rows}
                  rowKey={(r) => r.slug}
                  onRowClick={(r) => navigate(list.href(`/buses/${r.slug}`, { kind: data.group }))}
                  rowTo={(r) => list.href(`/buses/${r.slug}`, { kind: data.group })}
                  sort={sortSpec}
                  onSort={onSort}
                  zebra
                  stickyFirst
                />
              )}
              {data.total > 0 ? (
                <>
                  <Pager
                    offset={offset}
                    limit={LIMIT}
                    total={data.total}
                    shown={board.loading ? undefined : data.rows.length}
                    onOffset={list.setOffset}
                  />
                  <p className="hint panel__lead">§ leads to the satellites behind a number.</p>
                </>
              ) : null}
            </>
          )}
        </Async>
      </Panel>

      {searching && board.loading && !board.data ? null : (
        // nobody knows yet how many rows a search finds, so what stands below them waits for them
        <Async state={methodology} loadingLabel="Loading methodology">
          {(m) => <MethodologyPanel m={m} />}
        </Async>
      )}
    </div>
  );
}

/** Why the board is empty. */
const noneFound = ({ q, group }: BusesResponse & { q: string }) =>
  q ? (
    <>
      No {group === "bus" ? "bus model" : "manufacturer"} matches <q className="state__q">{q}</q>
    </>
  ) : (
    "No cohorts at this floor"
  );

/** One cohort, from its name to its monthly record. While it is on its way its frame is there
    already, with its name if anything knows it. */
export function BusPage({
  detail,
  slug,
  name,
  kind,
  board,
}: {
  detail: BusDetail | null;
  slug: string;
  /** its name, where the board has it already */
  name?: string;
  /** what the board below lists, and its address */
  kind: BusGroup;
  board: string;
}) {
  // an address without a kind has the makers below it, whatever its slug turns out to name
  const its = detail?.kind ?? kind;
  const b = detail?.benchmark;
  const retired = detail?.retired;
  const other = detail?.also_exists_as;
  return (
    <>
      <header className="vhead">
        <div>
          <Name name={b?.name ?? name} />
          <div className="idhead__badges">
            <span className="badge">
              {!detail
                ? "····"
                : detail.kind === "bus"
                  ? "bus model"
                  : b && isUnnamed(b.name)
                    ? "without a named maker"
                    : "manufacturer"}
            </span>
            {retired ? <span className="badge badge--conflict">retired</span> : null}
            {b && detail.kind === "manufacturer" && b.manufacturer_country ? (
              <span className="badge">{b.manufacturer_country}</span>
            ) : null}
            {b && detail.kind === "bus" && b.primary_manufacturer ? (
              <span className="badge">{b.primary_manufacturer}</span>
            ) : null}
            {detail?.full_name ? <span>{detail.full_name}</span> : null}
            {detail ? (
              <span className="hint">
                slug {slug} · methodology v
                {detail.provenance?.methodology_version ?? retired?.methodology_version ?? "?"}
              </span>
            ) : null}
          </div>
          <p className="vhead__desc">
            How soon these spacecraft go to work, how well they hold their orbit and how long they
            last, measured from public orbit data. The methodology at the end of the page defines
            every figure.
          </p>
          {b && its === "manufacturer" && isUnnamed(b.name) ? (
            <p className="idhead__note">
              GCAT lists the maker of these satellites as unknown. All they share is the country.
            </p>
          ) : null}
          {other ? (
            <p className="idhead__note">
              The {other.kind === "bus" ? "bus model" : "manufacturer"}{" "}
              <Link to={`/buses/${other.slug}?kind=${other.kind}`}>{other.name}</Link> has its own page.
            </p>
          ) : null}
        </div>
        <Link className="vhead__up" to={its === kind ? board : `/buses?kind=${its}`}>
          {its === "bus" ? "Every bus model" : "Every manufacturer"}
        </Link>
      </header>
      {detail ? <BusDetailPanel detail={detail} slug={slug} /> : <BusAhead />}
    </>
  );
}

/** What stands under a cohort's name until the numbers are there. */
function BusAhead() {
  return (
    <div className="stack ahead">
      <div className="grid grid--stats">
        <StatTile label="Fleet" lead />
        <StatTile label="Time to operational" />
        <StatTile label="Station-keeping share" />
        <StatTile label="Decayed share" />
      </div>
      <Loading label="Loading the benchmarks" rows={40} />
    </div>
  );
}

/** How many of a cohort's parts are listed before anybody asks for the rest. */
const PARTS_SHOWN = 15;

function BusDetailPanel({ detail, slug }: { detail: BusDetail; slug: string }) {
  const b = detail.benchmark;
  const parts = detail.constituents;
  // in the address, so that Back from one of the parts finds the list as it was
  const [params, setParams] = useSearchParams();
  const allParts = params.get("parts") === "all";
  const toggleParts = () => {
    const next = new URLSearchParams(params);
    if (allParts) next.delete("parts");
    else next.set("parts", "all");
    setParams(next, { replace: true });
  };
  /** A number that leads to the satellites behind it. Nothing has them for a retired cohort. */
  const traced = (of: string, value: string) =>
    retired ? (
      value
    ) : (
      <Link
        className="receipt-link"
        to={{ search: `${writeList(receiptsOf(of), RECEIPTS_LIST, params)}`, hash: RECEIPTS }}
        title="The satellites behind this number"
      >
        {value}
      </Link>
    );
  // A retired cohort has no live provenance: it is served from its archived snapshot, so every
  // section that reads live receipts is skipped rather than rendered against nothing.
  const retired = detail.retired ?? null;
  const cov = detail.provenance?.metric_coverage ?? null;
  // a metric the provenance does not cover reads as 0 of 0, never as a crash
  const cv = (k: string) => cov?.[k] ?? { n: 0, of: 0 };
  // of the cohort that the page is about: the record under a slug that has merged ends with it
  const history = useApi(() => getBusHistory(b.slug, detail.kind), [b.slug, detail.kind]);

  return (
    <div className="stack">
      {retired ? (
        <Panel title="This cohort is retired" meta={`last published ${retired.last_published_month}`}>
          <p className="hint">{retired.explanation}</p>
          <p className="hint" style={{ marginTop: 6 }}>
            The figures below are the archived snapshot from{" "}
            <span className="num">{retired.last_published_month}</span> under methodology v
            {retired.methodology_version}. They are kept addressable because they were published,
            and they are <strong>not current</strong>.
          </p>
        </Panel>
      ) : null}
      {detail.aliased_from ? (
        <p className="hint">
          Opened as <span className="mono-hi">{detail.aliased_from}</span>, a slug that merged
          into this cohort; the figures below are the survivor&rsquo;s.
        </p>
      ) : null}
      <div className="grid grid--stats">
        <StatTile
          lead
          label="Fleet"
          value={traced("fleet", fmtInt(b.fleet_total))}
          sub={
            <>
              on-orbit <span className="num">{fmtInt(b.fleet_on_orbit)}</span> · active{" "}
              <span className="num">{fmtInt(b.fleet_active)}</span>
              {detail.participation &&
              detail.participation.participated_total > b.fleet_total ? (
                <>
                  {" "}· participated{" "}
                  <span className="num" title={detail.participation.note}>
                    {fmtInt(detail.participation.participated_total)}
                  </span>
                </>
              ) : null}
            </>
          }
        />
        <StatTile
          label="Time to operational"
          value={
            b.median_days_to_operational !== null
              ? traced("tto", `${fmtNum(b.median_days_to_operational, 0)} d`)
              : "no data"
          }
          sub={nOf(b.tto_n, b.fleet_total)}
        />
        <StatTile
          label="Station-keeping share"
          value={
            b.station_keeping_share_pct !== null
              ? traced("station_keeping", fmtPct(b.station_keeping_share_pct))
              : "no data"
          }
          sub={
            <>
              {nOf(b.sk_n, b.fleet_total)}
              {b.p50_station_keeping_km !== null ? (
                <>
                  {" "}· p50 <span className="num">{fmtNum(b.p50_station_keeping_km, 3)} km</span>
                </>
              ) : null}
            </>
          }
        />
        <StatTile
          label="Decayed share"
          value={b.decayed_share_pct !== null ? fmtPct(b.decayed_share_pct) : "0%"}
          sub={
            b.median_lifetime_years !== null ? (
              <>
                median life <span className="num">{fmtNum(b.median_lifetime_years, 1)} yrs</span>
              </>
            ) : b.decayed_count || b.decayed_share_pct ? (
              "no lifetime on record"
            ) : (
              "none has decayed"
            )
          }
        />
      </div>

      <div className="grid grid--2">
        <Panel
          title={detail.kind === "manufacturer" ? "Bus models" : "Manufacturers"}
          meta={
            parts.length > PARTS_SHOWN && !allParts
              ? `the ${PARTS_SHOWN} with the largest fleets, of ${fmtInt(parts.length)}`
              : "largest fleet first"
          }
          flush
        >
          {parts.length === 0 ? (
            <EmptyState title="No constituents attributed" />
          ) : (
            <div className="table-wrap">
              <table className="dtable dtable--zebra">
                <thead>
                  <tr>
                    <th>{detail.kind === "manufacturer" ? "Bus model" : "Manufacturer"}</th>
                    <th className="is-num">Fleet</th>
                    <th className="is-num">On-orbit</th>
                  </tr>
                </thead>
                <tbody>
                  {(allParts ? parts : parts.slice(0, PARTS_SHOWN)).map((c) => (
                    <tr key={c.slug ?? "none"}>
                      <td>
                        {c.slug ? (
                          <Link
                            className="mono-hi"
                            to={`/buses/${c.slug}?kind=${detail.kind === "manufacturer" ? "bus" : "manufacturer"}`}
                          >
                            {c.name}
                          </Link>
                        ) : (
                          <Cell>{c.name}</Cell>
                        )}
                      </td>
                      <td className="is-num">{fmtInt(c.fleet_total)}</td>
                      <td className="is-num">{fmtInt(c.fleet_on_orbit)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {parts.length > PARTS_SHOWN ? (
            <div className="panel__lead">
              <MoreButton open={allParts} onToggle={toggleParts}>
                {allParts ? `Show the first ${PARTS_SHOWN}` : `Show all ${fmtInt(parts.length)}`}
              </MoreButton>
            </div>
          ) : null}
          {detail.orgs.length > 0 ? (
            <div className="panel__body" style={{ borderTop: "1px solid var(--rule)" }}>
              <span className="label">Constituent GCAT orgs</span>
              <div className="srckey" style={{ marginTop: 6 }}>
                {detail.orgs.map((o) => (
                  <span key={o.code} className="chip" title={o.rollup_source ?? undefined}>
                    {o.code} · {o.org_name ?? o.code} · {fmtInt(o.fleet_total)}
                  </span>
                ))}
              </div>
            </div>
          ) : null}
        </Panel>

        <Panel title="Fleet sample" meta="active and observed first" flush>
          {detail.pending_applications ? (
            <div className="panel__body" style={{ borderBottom: "1px solid var(--rule)" }}>
              <span className="label" title={detail.pending_applications.note}>
                <Link to={`/filings?applicant_slug=${detail.benchmark.slug}`}>Pending FCC applications</Link> ·{" "}
                <span className="num">{fmtInt(detail.pending_applications.pending_n)}</span>
              </span>
              <ul className="results results--whole" style={{ marginTop: 6 }}>
                {detail.pending_applications.sample.map((p) => (
                  <li key={p.file_number}>
                    <Link className="result-row" to={`/filings?q=${encodeURIComponent(p.file_number)}`}>
                      <span className="result-row__name mono-hi" title={p.description ?? undefined}>
                        {p.satellite_name ?? p.file_number}
                      </span>
                      <span className="result-row__meta">
                        <span className="num">{p.date_filed ?? "undated"}</span>
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {detail.satellites_sample.length === 0 ? (
            <EmptyState title="No satellites" />
          ) : (
            <ScrollList of="fleet">
              {detail.satellites_sample.map((s) => (
                <li key={s.satellite_id}>
                  <Link className="result-row" to={`/resolver/${s.satellite_id}`}>
                    <span className="result-row__name">
                      {s.canonical_name}
                      {s.bus_uncertain || s.manufacturer_uncertain ? (
                        <span className="muted" title="GCAT marks this attribution uncertain"> ?</span>
                      ) : null}
                    </span>
                    <span className="result-row__meta">
                      <span className="num">{s.norad_id ?? "no norad"}</span>
                    </span>
                    <StatusBadge status={s.canonical_status} />
                  </Link>
                </li>
              ))}
            </ScrollList>
          )}
        </Panel>
      </div>

      <div className="grid grid--2">
        {cov === null ? (
          // Retired cohort: coverage meters describe how much live evidence backs each metric,
          // and there is no live evidence to measure. Rendering zeroed meters would read as
          // "we looked and found nothing" rather than "this is not measured any more".
          <Panel title="Coverage and provenance" meta="not available for a retired cohort">
            <p className="hint">
              Coverage meters and provenance receipts describe live evidence, which a retired
              cohort no longer has. The archived figures above were computed under methodology v
              {retired?.methodology_version ?? "?"} when the cohort last resolved, and the
              monthly record below is unchanged.
            </p>
            <p className="hint">
              Confirm or dispute this attribution: email vibhavgupta2@gmail.com with subject
              {" "}&quot;Bus attribution: {b.name}&quot;.
            </p>
          </Panel>
        ) : (
        <Panel title="Coverage and provenance" meta={`source gcat · run #${detail.provenance?.ingest_run_id ?? "?"}`}>
          <CoverageMeter
            label="GP coverage"
            pct={b.fleet_total > 0 ? (100 * cv("gp_behavior").n) / b.fleet_total : 0}
            foot={nOf(cv("gp_behavior").n, b.fleet_total)}
          />
          <CoverageMeter
            label="Station-keeping observable"
            pct={b.fleet_total > 0 ? (100 * cv("station_keeping").n) / b.fleet_total : 0}
            foot={nOf(cv("station_keeping").n, b.fleet_total)}
          />
          <CoverageMeter
            label="Time-to-operational cohort"
            pct={b.fleet_total > 0 ? (100 * cv("time_to_operational").n) / b.fleet_total : 0}
            foot={nOf(cv("time_to_operational").n, b.fleet_total)}
          />
          <p className="hint">
            {cv("disposal").n > 0
              ? `Disposal verdicts: ${fmtInt(cv("disposal").n)}.`
              : `${NO_DISPOSAL_VERDICT}.`}{" "}
            Uncertain attributions: {fmtInt(detail.provenance?.uncertain_attributions ?? 0)}.
            Attribution built {fmtDate(detail.provenance?.built_at ?? null)}.
          </p>
          <p className="hint">
            Confirm or dispute this attribution by emailing vibhavgupta2@gmail.com with the subject
            {" "}&quot;Bus attribution: {b.name}&quot;. The attribution currently comes from GCAT
            alone, and an accepted correction cannot yet take precedence over it.
          </p>
        </Panel>
        )}

        <Panel title="Monthly record" meta="immutable snapshots">
          <Async state={history} loadingLabel="Loading snapshots">
            {(h) =>
              h.snapshots.length === 0 ? (
                <EmptyState title="No snapshots yet" message="Captured on the first refresh of each month." />
              ) : (
                <MonthlyRecord snapshots={h.snapshots} />
              )
            }
          </Async>
        </Panel>
      </div>

      {retired ? null : (
        <ReceiptsPanel
          slug={slug}
          kind={detail.kind}
          settled={!history.loading}
        />
      )}
    </div>
  );
}

/** GCAT keeps the satellites cataloged from number 100000 on in a second file, which was not
    loaded here until 14 November 2026, so these months were frozen without them (methodology
    section 7). A frozen month is never rewritten, so the table marks it instead. */
const isShortMonth = (month: string) => month >= "2026-07" && month < "2026-12";

/** One cohort's frozen months. */
export function MonthlyRecord({ snapshots }: { snapshots: BusSnapshot[] }) {
  return (
    <>
      <div className="table-wrap">
        <table className="dtable">
          <thead>
            <tr>
              <th>Month</th>
              <th className="is-num">Fleet</th>
              <th className="is-num">On-orbit</th>
              <th className="is-num">SK share</th>
              <th>Methodology</th>
            </tr>
          </thead>
          <tbody>
            {snapshots.map((s) => (
              <tr key={s.snapshot_month}>
                <td className="num">
                  {fmtDate(s.snapshot_month)}
                  {isShortMonth(s.snapshot_month) ? "*" : null}
                </td>
                <td className="is-num">{fmtInt(metricNum(s.metrics.fleet_total))}</td>
                <td className="is-num">{fmtInt(metricNum(s.metrics.fleet_on_orbit))}</td>
                <td className="is-num">
                  <Cell>{fmtPct(metricNum(s.metrics.station_keeping_share_pct))}</Cell>
                </td>
                <td>v{s.methodology_version}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {snapshots.some((s) => isShortMonth(s.snapshot_month)) ? (
        <p className="hint">
          * July to November 2026 leave out satellites cataloged from number 100000 on, because
          GCAT lists those in a second file that was not loaded here until 14 November 2026.
        </p>
      ) : null}
    </>
  );
}

/** `value` heads the column of each satellite's own figure. The fleet's is the status, which has a
    column already. */
const RECEIPT_METRICS: { key: string; label: string; value?: string }[] = [
  { key: "fleet", label: "Fleet" },
  { key: "station_keeping", label: "Station-keeping", value: "Altitude spread, km" },
  { key: "tto", label: "Time to operational", value: "Days from launch" },
  { key: "lifetime", label: "Lifetime", value: "Days in orbit" },
  { key: "coverage", label: "GP coverage", value: "Days with data" },
];

/** What the address holds of the receipts, beside the board's own: the figure, and the page of the
    satellites behind it. */
const RECEIPTS_LIST = {
  limit: 15,
  filters: { of: RECEIPT_METRICS.map((m) => m.key) },
  prefix: "receipts_",
};
/** The satellites behind a figure, from the first one on. */
const receiptsOf = (of: string) => ({ page: 1, sort: "", dir: "desc" as const, q: "", filters: { of } });

/** Under a receipts table: which satellites the metric counts, and that this group has none when
    the table is empty. Most groups have no time to operational (methodology 5.2). */
export function ReceiptsCohort({ total, cohort }: { total: number; cohort: string }) {
  return (
    <>
      {total === 0 ? <EmptyState title="No satellites in this cohort" /> : null}
      <div className="panel__body" style={{ paddingTop: 8, paddingBottom: 8 }}>
        <span className="hint">Cohort: {cohort}.</span>
      </div>
    </>
  );
}

export function ReceiptsTable({ metric, rows }: { metric: string; rows: BusReceiptRow[] }) {
  const value = RECEIPT_METRICS.find((m) => m.key === metric)?.value;
  return (
    <div className="table-wrap">
      <table className="dtable dtable--zebra">
        <thead>
          <tr>
            <th>Satellite</th>
            <th className="is-num">NORAD</th>
            <th>Status</th>
            {value ? <th className="is-num">{value}</th> : null}
            <th>Source row</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.satellite_id}>
              <td>
                <Link className="mono-hi" to={`/resolver/${r.satellite_id}`}>
                  {r.canonical_name}
                </Link>
              </td>
              <td className="is-num">
                <Cell>{r.norad_id}</Cell>
              </td>
              <td>
                <StatusBadge status={r.canonical_status} />
              </td>
              {value ? (
                <td className="is-num">
                  <Cell>{r.value === null ? null : String(r.value)}</Cell>
                </td>
              ) : null}
              <td>
                <span className="hint">
                  {r.source} {r.source_key} · run #{r.ingest_run_id}
                  {r.bus_uncertain || r.manufacturer_uncertain ? " · uncertain" : ""}
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The receipts: per-satellite rows behind one headline metric, straight from the API. A number that
    leads here opens them at that metric. */
function ReceiptsPanel({
  slug,
  kind,
  settled,
}: {
  slug: string;
  kind: BusGroup;
  /** whether the panels above have what they show, and will not push this one down */
  settled: boolean;
}) {
  const list = useListParams(RECEIPTS_LIST);
  const metric = list.filters.of;
  const { offset } = list;
  const { limit } = RECEIPTS_LIST;
  const receipts = useApi(
    () => getBusProvenance(slug, metric, kind, limit, offset),
    [slug, kind, metric, offset],
    { keep: true, keepKey: [slug, kind, metric].join(" ") },
  );
  // only a number leads here with the hash: the tabs and the pages below leave it out
  const { hash } = useLocation();
  const heading = useRevealDetail({
    id: hash === RECEIPTS ? `${slug} ${metric}` : null,
    ready: settled && !receipts.loading,
  });

  return (
    <Panel
      title="Receipts"
      heading={heading}
      meta={
        <>
          every number traces to source rows ·{" "}
          <a href={`/api/buses/${slug}/provenance?metric=${metric}&kind=${kind}`} target="_blank" rel="noreferrer">
            as JSON
          </a>
        </>
      }
      flush
    >
      <div className="review-filters">
        <div className="tabs tabs--sub">
          {RECEIPT_METRICS.map((m) => (
            <button
              key={m.key}
              type="button"
              className={`tab${metric === m.key ? " is-active" : ""}`}
              aria-pressed={metric === m.key}
              onClick={() => list.set({ filters: { of: m.key } })}
            >
              {m.label}
            </button>
          ))}
        </div>
      </div>
      <Async state={receipts} loadingLabel="Loading receipts">
        {(data) => (
          <>
            <ReceiptsTable metric={data.metric} rows={data.rows} />
            <ReceiptsCohort total={data.total} cohort={data.cohort} />
            <Pager
              offset={offset}
              limit={limit}
              total={data.total}
              shown={receipts.loading ? undefined : data.rows.length}
              onOffset={list.setOffset}
            />
          </>
        )}
      </Async>
    </Panel>
  );
}

export function MethodologyPanel({ m }: { m: BusMethodology }) {
  return (
    <Panel
      className="panel--keep"
      title="Methodology"
      meta={
        <a href={m.doc_url} target="_blank" rel="noreferrer">
          v{m.version} · {m.updated_at} · full doc on GitHub →
        </a>
      }
    >
      <p className="hint" style={{ marginBottom: 10 }}>{m.purpose}</p>

      <div className="grid grid--2">
        <div>
          <span className="label">Metric definitions</span>
          <ul className="results results--whole" style={{ marginTop: 6 }}>
            {m.metrics.map((x) => (
              <li key={x.key} style={{ padding: "6px 0", borderBottom: "1px solid var(--rule)" }}>
                <span className="mono-hi">{x.label}</span>
                <span className="hint" style={{ display: "block" }}>{x.definition}</span>
              </li>
            ))}
          </ul>
        </div>
        <div>
          <span className="label">Known limitations</span>
          <ul className="results results--whole" style={{ marginTop: 6 }}>
            {m.limitations.map((x, i) => (
              <li key={i} style={{ padding: "6px 0", borderBottom: "1px solid var(--rule)" }}>
                <span className="hint">{x}</span>
              </li>
            ))}
          </ul>
          <span className="label" style={{ marginTop: 12, display: "block" }}>Provenance</span>
          <p className="hint">{m.provenance_guarantee}</p>
          <span className="label" style={{ marginTop: 12, display: "block" }}>Corrections</span>
          <p className="hint">{m.correction_channel}</p>
        </div>
      </div>

      <p className="hint">
        Inclusion: {m.inclusion} Default cohort floor: n ≥ {m.cohort_minimum}. Refresh: {m.refresh}
      </p>
    </Panel>
  );
}

import { Fragment, useId } from "react";
import { Link } from "react-router-dom";
import { getStarlink } from "../api/client";
import type { StarlinkLaunch, StarlinkMonth, StarlinkReentry, StarlinkResponse } from "../api/types";
import { useApi } from "../hooks/useApi";
import { useWidth } from "../hooks/useWidth";
import { fmtInt, fmtPct } from "../lib/format";
import { daysBetween, longDate, monthAbbr, monthYear, plural, shortDate, vagueDate } from "../lib/stories";
import { Panel } from "../components/Panel";
import { StatTile } from "../components/StatTile";
import { Cell, DataTable, type Column } from "../components/DataTable";
import { Async, EmptyState } from "../components/States";
import { colPath, compactTick, niceTicks } from "../components/Stories";

/* =============================================================================
   The Starlink hub: one question, answered from /api/starlink. Every number on
   the page comes from that payload. A Starlink satellite is a payload whose
   name starts with "Starlink" (prototypes named TINTIN are left out), so the
   count does not wait for the catalogs to name an owner for new launches.
   ============================================================================= */

/** "October 16, 2026". */
function fullDate(iso: string): string {
  return `${longDate(iso)}, ${iso.slice(0, 4)}`;
}

/** The page's one-sentence answer. */
export function starlinkAnswer(s: StarlinkResponse): string {
  return `${plural(s.in_orbit, "Starlink satellite")} ${s.in_orbit === 1 ? "was" : "were"} in orbit on ${fullDate(
    s.as_of,
  )}, counted from the public satellite catalogs.`;
}

/** Share of the in-orbit count with an active status, or null when status is unavailable. */
function operationalPct(s: StarlinkResponse): number | null {
  if (s.operational === null || s.in_orbit === 0) return null;
  return (100 * s.operational) / s.in_orbit;
}

function timeUp(r: StarlinkReentry): string | null {
  if (!r.launched || vagueDate(r.date, r.decay_precision)) return null;
  const days = daysBetween(r.launched, r.date);
  if (days < 0) return null;
  if (days < 365) return plural(days, "day");
  return `${(Math.round((days / 365.25) * 10) / 10).toFixed(1)} years`;
}

/* ---- the month-by-month chart ---------------------------------------------- */

/** Satellites in orbit at each month end (a line), and launched and reentered per month
    (columns) on the same month axis. The partial month is hatched and its point hollow. */
export function StarlinkChart({ s }: { s: StarlinkResponse }) {
  const [ref, W] = useWidth<HTMLDivElement>();
  const hatch = useId().replace(/:/g, "");
  const months = s.monthly;
  if (months.length === 0) {
    return (
      <EmptyState
        title="No monthly series yet"
        message="No Starlink launch is on record up to the reference date."
      />
    );
  }
  const partial = months.find((m) => m.partial);
  const last = months[months.length - 1];
  const peak = months.reduce((a, m) => (m.in_orbit > a.in_orbit ? m : a), months[0]);

  const mL = 40;
  const mR = 8;
  const plotW = Math.max(0, W - mL - mR);
  const band = plotW / months.length;
  const xMid = (i: number) => mL + i * band + band / 2;
  // year labels: every January, thinned when a year is narrower than its label, and the first month
  // if there is room before the next January
  const yearEvery = band * 12 >= 40 ? 1 : 2;
  const firstFits = band * (13 - Number(months[0].month.slice(5))) >= 40;
  const yearLabel = (m: StarlinkMonth, i: number) =>
    (m.month.endsWith("-01") || (i === 0 && firstFits)) && Number(m.month.slice(0, 4)) % yearEvery === 0;

  // top: in orbit
  const H1 = 200;
  const t1 = 16;
  const b1 = 8;
  const ticks1 = niceTicks(Math.max(...months.map((m) => m.in_orbit)));
  const max1 = ticks1[ticks1.length - 1] || 1;
  const y1 = (v: number) => t1 + (H1 - t1 - b1) * (1 - v / max1);
  const line = months.map((m, i) => `${i ? "L" : "M"}${xMid(i)},${y1(m.in_orbit)}`).join("");
  const area = `${line}L${xMid(months.length - 1)},${y1(0)}L${xMid(0)},${y1(0)}Z`;

  // bottom: launched and reentered per month
  const H2 = 150;
  const t2 = 10;
  const b2 = 34;
  const ticks2 = niceTicks(Math.max(...months.map((m) => Math.max(m.launched, m.reentered))));
  const max2 = ticks2[ticks2.length - 1] || 1;
  const plotH2 = H2 - t2 - b2;
  const y2 = (v: number) => t2 + plotH2 - (v / max2) * plotH2;
  const barW = Math.max(1, Math.min(10, (band - 2) / 2));

  const summary =
    `Starlink satellites in orbit at each month end, ${monthYear(months[0].month)} to ` +
    `${monthYear(last.month)}: ${fmtInt(last.in_orbit)} at the latest point, the most in ` +
    `${monthYear(peak.month)} with ${fmtInt(peak.in_orbit)}.` +
    (partial ? ` ${monthYear(partial.month)} runs through ${longDate(s.as_of)}.` : "");

  return (
    <>
      <div className="legend" aria-hidden="true">
        <span className="legend__item">
          <span className="legend__swatch legend__swatch--signal" />
          in orbit at month end (line), launched (columns)
        </span>
        <span className="legend__item">
          <span className="legend__swatch legend__swatch--muted" />
          reentered
        </span>
        {partial ? (
          <span className="legend__item">
            <span className="legend__swatch legend__swatch--hatch" />
            {monthAbbr(partial.month)} so far
          </span>
        ) : null}
      </div>
      <div ref={ref} className="story-chart">
        {W > 0 ? (
          <>
            <svg width={W} height={H1} viewBox={`0 0 ${W} ${H1}`} role="img" aria-label={summary}>
              {ticks1.map((t) => (
                <g key={t}>
                  <line x1={mL} x2={W - mR} y1={y1(t)} y2={y1(t)} className="story-chart__grid" />
                  <text x={mL - 6} y={y1(t) + 3.5} textAnchor="end">
                    {compactTick(t)}
                  </text>
                </g>
              ))}
              <path d={area} fill="var(--signal)" opacity={0.1} />
              <path
                d={line}
                fill="none"
                stroke="var(--signal)"
                strokeWidth={2}
                strokeLinejoin="round"
                strokeLinecap="round"
              />
              <circle
                cx={xMid(months.length - 1)}
                cy={y1(last.in_orbit)}
                r={4}
                fill={last.partial ? "var(--surface)" : "var(--signal)"}
                stroke={last.partial ? "var(--signal)" : "var(--surface)"}
                strokeWidth={2}
              />
              <text
                x={xMid(months.length - 1) - 8}
                y={y1(last.in_orbit) - 8}
                textAnchor="end"
                className="story-chart__value"
              >
                {fmtInt(last.in_orbit)}
              </text>
              {months.map((m, i) => (
                <rect
                  key={m.month}
                  x={mL + i * band}
                  y={t1}
                  width={band}
                  height={H1 - t1 - b1}
                  fill="transparent"
                  className="story-chart__hit"
                >
                  <title>
                    {`${monthYear(m.month)}${m.partial ? ` (through ${longDate(s.as_of)})` : ""}: ${fmtInt(
                      m.in_orbit,
                    )} in orbit`}
                  </title>
                </rect>
              ))}
              <line x1={mL} x2={W - mR} y1={y1(0)} y2={y1(0)} className="story-chart__axis" />
            </svg>
            <svg
              width={W}
              height={H2}
              viewBox={`0 0 ${W} ${H2}`}
              role="img"
              aria-label={`Starlink satellites launched and reentered per month, ${monthYear(
                months[0].month,
              )} to ${monthYear(last.month)}.`}
            >
              <defs>
                <pattern
                  id={hatch}
                  width={5}
                  height={5}
                  patternUnits="userSpaceOnUse"
                  patternTransform="rotate(45)"
                >
                  <rect width={5} height={5} fill="var(--signal-wash)" />
                  <line x1={0} y1={0} x2={0} y2={5} stroke="var(--signal)" strokeWidth={2} />
                </pattern>
              </defs>
              {ticks2.map((t) => (
                <g key={t}>
                  <line x1={mL} x2={W - mR} y1={y2(t)} y2={y2(t)} className="story-chart__grid" />
                  <text x={mL - 6} y={y2(t) + 3.5} textAnchor="end">
                    {compactTick(t)}
                  </text>
                </g>
              ))}
              {months.map((m, i) => {
                const x0 = mL + i * band + (band - (2 * barW + (band >= 4 ? 1 : 0))) / 2;
                return (
                  <g key={m.month}>
                    {m.launched > 0 ? (
                      <path
                        d={colPath(x0, y2(m.launched), barW, y2(0) - y2(m.launched))}
                        fill={m.partial ? `url(#${hatch})` : "var(--signal)"}
                      />
                    ) : null}
                    {m.reentered > 0 ? (
                      <path
                        d={colPath(
                          x0 + barW + (band >= 4 ? 1 : 0),
                          y2(m.reentered),
                          barW,
                          y2(0) - y2(m.reentered),
                        )}
                        fill="var(--ink-faint)"
                        opacity={m.partial ? 0.55 : 1}
                      />
                    ) : null}
                    {yearLabel(m, i) ? (
                      <text x={mL + i * band} y={H2 - b2 + 16} textAnchor="start" className="story-chart__year">
                        {m.month.slice(0, 4)}
                      </text>
                    ) : null}
                    <rect
                      x={mL + i * band}
                      y={t2}
                      width={band}
                      height={plotH2}
                      fill="transparent"
                      className="story-chart__hit"
                    >
                      <title>
                        {`${monthYear(m.month)}${m.partial ? " (so far)" : ""}: ${fmtInt(
                          m.launched,
                        )} launched, ${fmtInt(m.reentered)} reentered`}
                      </title>
                    </rect>
                  </g>
                );
              })}
              <line x1={mL} x2={W - mR} y1={y2(0)} y2={y2(0)} className="story-chart__axis" />
            </svg>
          </>
        ) : null}
      </div>
      <div className="sr-only">
        <table>
          <caption>Starlink satellites by month</caption>
          <thead>
            <tr>
              <th scope="col">Month</th>
              <th scope="col">Launched</th>
              <th scope="col">Reentered</th>
              <th scope="col">In orbit at month end</th>
            </tr>
          </thead>
          <tbody>
            {months.map((m) => (
              <tr key={m.month}>
                <th scope="row">
                  {monthYear(m.month)}
                  {m.partial ? " (so far)" : ""}
                </th>
                <td>{m.launched}</td>
                <td>{m.reentered}</td>
                <td>{m.in_orbit}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

/* ---- tables ------------------------------------------------------------------ */

const LAUNCH_COLS: Column<StarlinkLaunch>[] = [
  { key: "date", header: "Date", render: (r) => <span className="num">{r.date}</span> },
  {
    key: "lead",
    header: "Lead satellite",
    render: (r) => (
      <span className="and-more">
        <Link to={`/resolver/${r.lead_satellite_id}`}>{r.lead_name}</Link>
        {r.payloads > 1 ? <span className="muted">{` and ${fmtInt(r.payloads - 1)} more`}</span> : null}
      </span>
    ),
  },
  { key: "payloads", header: "Starlink payloads", num: true, render: (r) => fmtInt(r.payloads) },
];

const REENTRY_COLS: Column<StarlinkReentry>[] = [
  {
    key: "date",
    header: "Reentered",
    render: (r) => <span className="num">{vagueDate(r.date, r.decay_precision) ?? r.date}</span>,
  },
  {
    key: "name",
    header: "Satellite",
    render: (r) => <Link to={`/resolver/${r.satellite_id}`}>{r.name}</Link>,
  },
  { key: "norad", header: "NORAD", num: true, render: (r) => <Cell>{r.norad_id}</Cell> },
  {
    key: "launched",
    header: "Launched",
    render: (r) => <Cell>{r.launched ? <span className="num">{r.launched}</span> : null}</Cell>,
  },
  { key: "up", header: "Time up", num: true, render: (r) => <Cell>{timeUp(r)}</Cell> },
];

/* ---- the page body ------------------------------------------------------------ */

/** "Oct 16, 2026", as api/starlink_head.py day() writes it. */
function catalogDate(iso: string): string {
  return `${shortDate(iso)}, ${iso.slice(0, 4)}`;
}

/** The FAQ, each answer built from the live payload. This is a port of faq() in
    api/starlink_head.py, which writes the same questions into the FAQPage JSON-LD and the
    server-rendered body: keep the two identical. Both are checked against
    api/fixtures/starlink_faq.json (here and in tests/test_starlink_head.py). */
export function starlinkFaq(s: StarlinkResponse): { q: string; a: string }[] {
  const asOf = catalogDate(s.as_of);
  const since = s.first_launch ? ` from the first launch on ${catalogDate(s.first_launch)}` : "";
  return [
    {
      q: "How many Starlink satellites are in orbit?",
      a:
        `${fmtInt(s.in_orbit)} as of ${asOf}: every Starlink satellite launched by that date ` +
        "that has no recorded reentry on or before it." +
        (s.operational === null
          ? ""
          : ` Of those, ${fmtInt(s.operational)} have an active latest status in the catalogs ` +
            "(a catalog status, not a SpaceX figure)."),
    },
    {
      q: "How many Starlink satellites have been launched?",
      a: `${fmtInt(s.launched_total)}${since} through ${asOf}, ${fmtInt(s.launched_ytd)} of them in ${s.year}.`,
    },
    {
      q: "How many Starlink satellites have reentered or fallen back to Earth?",
      a:
        `${fmtInt(s.reentered_total)} had reentered the atmosphere by ${asOf}: ` +
        `${fmtInt(s.reentered_ytd)} in ${s.year} and ${fmtInt(s.reentered_30d)} in the 30 days to ${asOf}.`,
    },
    {
      q: "Which satellites count as Starlink here?",
      a:
        "Payloads whose catalog name begins with Starlink, Direct-to-Cell satellites included. " +
        "A newly launched satellite counts once a catalog lists it under a Starlink name. " +
        "The TINTIN prototypes are not counted, and neither are the rocket bodies and debris from Starlink launches.",
    },
    {
      q: "Why does this count differ from other Starlink counts?",
      a:
        "This page counts payloads by name, through the latest catalog update. Counts that go by owner, " +
        "such as the constellation race on the Overview, can count a new satellite only once a catalog " +
        "names its owner, and that attribution lags behind new launches. Operator figures and other " +
        "trackers can also differ in what they count as in orbit.",
    },
  ];
}

export function StarlinkBody({ s }: { s: StarlinkResponse }) {
  const pct = operationalPct(s);
  const partial = s.monthly.find((m) => m.partial);
  return (
    <>
      <p className="dispatch">{starlinkAnswer(s)}</p>
      <p className="dispatch__asof">
        As of <span className="num">{fullDate(s.as_of)}</span>, from the latest successful catalog
        ingest.
      </p>

      {/* Every figure in full. Shortened to one decimal, the count in orbit and the count in
          operation both read 11.1K, under a sentence that has just given one of them exactly. */}
      <div className="grid grid--stats grid--stats-3">
        <StatTile
          lead
          hero
          label="In orbit"
          value={fmtInt(s.in_orbit)}
          sub="Launched and not reentered by the reference date."
        />
        <StatTile
          label="Operational"
          value={s.operational === null ? "n/a" : fmtInt(s.operational)}
          sub={
            s.operational === null
              ? "Status data is unavailable for this count."
              : (
                  <>
                    <span className="num">{fmtPct(pct)}</span> of those in orbit. Status as the
                    catalogs report it.
                  </>
                )
          }
        />
        <StatTile
          label="Launched"
          value={fmtInt(s.launched_total)}
          sub={s.first_launch ? <>since <span className="num">{s.first_launch}</span></> : "in total"}
        />
        <StatTile
          label="Reentered"
          value={fmtInt(s.reentered_total)}
          sub="with a reentry date on record"
        />
        <StatTile
          label={`Launched in ${s.year}`}
          value={fmtInt(s.launched_ytd)}
          sub={
            <>
              through <span className="num">{s.as_of}</span>
            </>
          }
        />
        <StatTile
          label="Reentered, last 30 days"
          value={fmtInt(s.reentered_30d)}
          sub={
            <>
              <span className="num">{fmtInt(s.reentered_ytd)}</span> in {s.year} so far
            </>
          }
        />
      </div>

      <Panel title="Month by month" meta="Starlink payloads">
        <StarlinkChart s={s} />
        <p className="hint story__hint">
          The line is the number in orbit at the end of each month. The columns are the satellites
          launched and reentered in that month, by launch date and reentry (decay) date.
          {partial
            ? ` ${monthYear(partial.month)} is partial: it runs through ${longDate(s.as_of)}, and its point is the count on that day.`
            : ""}
        </p>
      </Panel>

      <div className="grid grid--2 stories-row">
        <Panel title="Recent launches" meta="newest first" flush>
          {s.recent_launches.length > 0 ? (
            <DataTable
              columns={LAUNCH_COLS}
              rows={s.recent_launches}
              rowKey={(r) => `${r.date}-${r.lead_satellite_id}`}
            />
          ) : (
            <EmptyState title="No launches on record" />
          )}
        </Panel>
        <Panel title="Recent reentries" meta="newest first" flush>
          {s.recent_reentries.length > 0 ? (
            <DataTable columns={REENTRY_COLS} rows={s.recent_reentries} rowKey={(r) => r.satellite_id} />
          ) : (
            <EmptyState title="No reentries on record" />
          )}
        </Panel>
      </div>

      <Panel title="How this is counted">
        <p className="faq__a">
          A Starlink satellite here is a payload whose cataloged name starts with
          &quot;Starlink&quot;, in any letter case. The TINTIN
          prototypes are left out. Rocket bodies and debris are never counted. A satellite is in
          orbit on a date when it was launched on or before that date and has no reentry date on
          or before it. Operational means its latest status in the catalogs is active.
        </p>
        <p className="faq__a">
          The <Link to="/">Overview</Link>&apos;s constellation race counts payloads by current
          owner, so it can only count a new satellite once the catalogs name SpaceX as its owner.
          Owner attribution lags behind new launches, so that chart stops at the last month the
          catalogs have attributed. Counting by name includes a new satellite once a catalog lists
          it under a Starlink name, which does not wait for an owner, so this page runs later than
          that chart and the two counts differ. A piece still cataloged as &quot;OBJECT
          A&quot; after a launch is not counted yet.
        </p>
      </Panel>

      <Panel title="Questions">
        <div className="faq">
          {starlinkFaq(s).map((f) => (
            <Fragment key={f.q}>
              <h3 className="faq__q">{f.q}</h3>
              <p className="faq__a">{f.a}</p>
            </Fragment>
          ))}
        </div>
      </Panel>
    </>
  );
}

export function Starlink() {
  const state = useApi(() => getStarlink(), []);
  return (
    <div className="view fadein">
      <header className="vhead">
        <div>
          <h1 className="vhead__title">How many Starlink satellites are in orbit?</h1>
        </div>
      </header>
      <Async state={state} loadingLabel="Loading the Starlink counts" loadingRows={10}>
        {(s) => <StarlinkBody s={s} />}
      </Async>
    </div>
  );
}

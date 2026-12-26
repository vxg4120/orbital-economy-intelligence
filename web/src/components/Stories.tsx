import { useId, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import type {
  ChangedObject,
  ChangesFeed,
  ChangesGroup,
  ChangesResponse,
  EnvironmentResponse,
  StoriesReentry,
  StoriesResponse,
  UpcomingReentries,
  UpcomingReentry,
} from "../api/types";
import { useWidth } from "../hooks/useWidth";
import { fmtInt, fmtPct } from "../lib/format";
import { readSession, writeSession } from "../lib/session";
import {
  CONSTELLATION_NAMES,
  daysBetween,
  lastTwelve,
  longDate,
  monthAbbr,
  monthYear,
  operatorName,
  plural,
  shortDate,
  stormSentence,
  vagueDate,
} from "../lib/stories";
import { countedFrom, coveredThrough, HOW_SURE } from "../lib/reentries";
import { statusMeta } from "../lib/status";
import { Panel } from "./Panel";
import { EmptyState } from "./States";
import { StatusBadge } from "./StatusBadge";

/* =============================================================================
   The landing's story panels. Each one is a headline sentence computed from
   /api/stories, one visual, and a one-line note on how the numbers were made.
   Charts are hand-rolled SVG drawn in real pixels (useWidth), so labels keep
   their size on a phone; every chart carries role="img", an aria-label summary,
   <title> tooltips and a screen-reader table.
   ============================================================================= */

/** A column with a 4px rounded data end and a square foot on the baseline. */
export function colPath(x: number, y: number, w: number, h: number): string {
  const r = Math.min(4, w / 2, h);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

/** Clean axis ticks from zero: steps of 1, 2 or 5 times a power of ten, three or four of them. */
export function niceTicks(max: number, target = 3): number[] {
  const raw = Math.max(1, max) / target;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((k) => k * pow).find((s) => s >= raw) ?? 10 * pow;
  const top = Math.ceil(max / step) * step;
  const ticks: number[] = [];
  for (let v = 0; v <= top + 1e-9; v += step) ticks.push(v);
  return ticks;
}

export function compactTick(v: number): string {
  return v >= 1000 ? `${Math.round(v / 100) / 10}K` : String(v);
}

/* ---- a. Launch tempo ------------------------------------------------------- */

export function LaunchTempo({ s }: { s: StoriesResponse }) {
  const [ref, W] = useWidth<HTMLDivElement>();
  const hatch = useId().replace(/:/g, "");
  const months = s.launches_monthly;
  if (months.length === 0) {
    return <EmptyState title="No launch history yet" message="The monthly series is empty." />;
  }
  const full = months.filter((m) => !m.partial).slice(-12);
  const launched12 = lastTwelve(s, "launched");
  const reentered12 = lastTwelve(s, "reentered");
  const partial = months.find((m) => m.partial);
  const peak = months.reduce((a, m) => (m.launched > a.launched ? m : a), months[0]);

  const H = 230;
  const mT = 20;
  const mB = 36;
  const mL = 36;
  const mR = 2;
  const plotH = H - mT - mB;
  const plotW = Math.max(0, W - mL - mR);
  const ticks = niceTicks(Math.max(...months.map((m) => Math.max(m.launched, m.reentered))));
  const yMax = ticks[ticks.length - 1] || 1;
  const band = months.length ? plotW / months.length : 0;
  const barW = Math.max(3, Math.min(16, (band - 8) / 2));
  const y = (v: number) => mT + plotH - (v / yMax) * plotH;
  const labelEvery = band >= 34 ? 1 : 2;
  const lastFull = full[full.length - 1];

  const summary =
    `Payloads launched and reentered per month, ${monthYear(months[0].month)} to ` +
    `${monthYear(months[months.length - 1].month)}. Launches peaked at ${fmtInt(peak.launched)} ` +
    `in ${monthYear(peak.month)}.` +
    (partial ? ` ${monthYear(partial.month)} is partial.` : "");

  return (
    <Panel title="Launch tempo" meta="payloads per month">
      <p className="story__lead">
        {full.length === 12
          ? `${fmtInt(launched12)} payloads were launched in the 12 months to ${monthYear(
              lastFull.month,
            )}, and ${fmtInt(reentered12)} came back down.`
          : `${fmtInt(launched12)} payloads were launched in the months shown, and ${fmtInt(
              reentered12,
            )} came back down.`}
      </p>
      <div className="legend" aria-hidden="true">
        <span className="legend__item">
          <span className="legend__swatch legend__swatch--signal" />
          launched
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
          <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={summary}>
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
            {ticks.map((t) => (
              <g key={t}>
                <line x1={mL} x2={W - mR} y1={y(t)} y2={y(t)} className="story-chart__grid" />
                <text x={mL - 6} y={y(t) + 3.5} textAnchor="end">
                  {compactTick(t)}
                </text>
              </g>
            ))}
            {months.map((m, i) => {
              const x0 = mL + i * band + (band - (2 * barW + 2)) / 2;
              const hl = y(0) - y(m.launched);
              const hr = y(0) - y(m.reentered);
              const showLabel = (months.length - 1 - i) % labelEvery === 0;
              const isJan = m.month.endsWith("-01") || i === 0;
              const isLastFull = lastFull && m.month === lastFull.month;
              return (
                <g key={m.month}>
                  {m.launched > 0 ? (
                    <path
                      d={colPath(x0, y(m.launched), barW, hl)}
                      fill={m.partial ? `url(#${hatch})` : "var(--signal)"}
                    />
                  ) : null}
                  {m.reentered > 0 ? (
                    <path
                      d={colPath(x0 + barW + 2, y(m.reentered), barW, hr)}
                      fill="var(--ink-faint)"
                      opacity={m.partial ? 0.55 : 1}
                    />
                  ) : null}
                  {isLastFull ? (
                    <>
                      {/* the reentered value only where the band leaves it room */}
                      <text
                        x={x0 + barW / 2}
                        y={y(m.launched) - 5}
                        textAnchor="middle"
                        className="story-chart__value"
                      >
                        {fmtInt(m.launched)}
                      </text>
                      {band >= 34 ? (
                        <text
                          x={x0 + barW * 1.5 + 2}
                          y={y(m.reentered) - 5}
                          textAnchor="middle"
                          className="story-chart__value"
                        >
                          {fmtInt(m.reentered)}
                        </text>
                      ) : null}
                    </>
                  ) : null}
                  {showLabel ? (
                    <text x={mL + i * band + band / 2} y={H - mB + 15} textAnchor="middle">
                      {monthAbbr(m.month)}
                    </text>
                  ) : null}
                  {showLabel && isJan ? (
                    <text
                      x={mL + i * band + band / 2}
                      y={H - mB + 29}
                      textAnchor="middle"
                      className="story-chart__year"
                    >
                      {m.month.slice(0, 4)}
                    </text>
                  ) : null}
                  <rect
                    x={mL + i * band}
                    y={mT}
                    width={band}
                    height={plotH}
                    fill="transparent"
                    className="story-chart__hit"
                  >
                    <title>
                      {`${monthYear(m.month)}${m.partial ? " (so far)" : ""}: ${fmtInt(
                        m.launched,
                      )} payloads launched, ${fmtInt(m.reentered)} reentered`}
                    </title>
                  </rect>
                </g>
              );
            })}
            <line x1={mL} x2={W - mR} y1={y(0)} y2={y(0)} className="story-chart__axis" />
          </svg>
        ) : null}
      </div>
      {/* the wrapper takes the 1px clip box: a table treats that size as a minimum and, at
          360px, was the one box reaching past the viewport */}
      <div className="sr-only">
        <table>
          <caption>Payloads launched and reentered per month</caption>
          <thead>
            <tr>
              <th scope="col">Month</th>
              <th scope="col">Launched</th>
              <th scope="col">Reentered</th>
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
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="hint story__hint">
        Payloads only, counted by launch date and by reentry (decay) date in the resolved catalog.
        {partial ? ` ${monthYear(partial.month)} runs through ${longDate(s.as_of)}.` : ""}
      </p>
    </Panel>
  );
}

/* ---- b. Latest launches ---------------------------------------------------- */

export function LatestLaunches({ s }: { s: StoriesResponse }) {
  const rows = s.recent_launches;
  if (rows.length === 0) {
    return (
      <Panel title="Latest launches" meta="newest first">
        <p className="story__lead">No launch with a payload is cataloged in the last 90 days.</p>
      </Panel>
    );
  }
  const total = rows.reduce((n, r) => n + r.payloads, 0);
  const pending = rows.filter((r) => !r.owner_attributed).length;
  const oldest = rows[rows.length - 1].date;
  const newest = rows[0].date;
  const count = rows.length === 10 ? "ten" : String(rows.length);
  // the attribution frontier is not a fixed lag (on 2026-11-13 GCAT still named nothing past
  // the 5-digit NORAD rollover of July 2026), so the reason names the month the API computes
  const through = s.attribution.complete_through;
  const allPending = through
    ? ` All of those launches are still cataloged under a country or placeholder owner, because company attribution in the catalog is complete only through ${monthYear(through)}.`
    : " All of those launches are still cataloged under a country or placeholder owner, because company attribution in the catalog is incomplete for every month scanned.";
  return (
    <Panel title="Latest launches" meta="newest first">
      <p className="story__lead">
        {`The ${count} newest launches carried ${plural(total, "payload")} between ${longDate(
          oldest,
          s.as_of,
        )} and ${longDate(newest, s.as_of)}.`}
        {pending === rows.length
          ? allPending
          : pending > 0
            ? ` Of those launches, ${fmtInt(pending)} ${pending === 1 ? "is" : "are"} still cataloged mainly under a country or placeholder owner rather than a company.`
            : ""}
      </p>
      <ol className="launches">
        {rows.map((r) => (
          <li key={r.launch_key} className="launch">
            <span className="launch__date num">{shortDate(r.date)}</span>
            <span className="launch__body">
              <span className="launch__name">
                <Link to={`/resolver/${r.lead_satellite_id}`}>{r.lead_name}</Link>
                {r.payloads > 1 ? (
                  <span className="launch__more"> and {fmtInt(r.payloads - 1)} more</span>
                ) : null}
              </span>
              <span className="launch__owner">
                {operatorName(r.owner)}
                {r.owners > 1 ? ` and ${plural(r.owners - 1, "other owner")}` : ""}
                {!r.owner_attributed && pending < rows.length ? (
                  <span
                    className="pending-mark"
                    title="The owner is cataloged only as a country or placeholder until GCAT names the company."
                  >
                    awaiting company attribution
                  </span>
                ) : null}
              </span>
            </span>
            <span className="launch__n num" title={`${fmtInt(r.objects)} cataloged objects, ${fmtInt(r.payloads)} of them payloads`}>
              {fmtInt(r.payloads)}
              <span className="launch__unit">{r.payloads === 1 ? " payload" : " payloads"}</span>
            </span>
          </li>
        ))}
      </ol>
      <p className="hint story__hint">
        A launch is every object sharing a COSPAR launch number. The lead is its first payload
        with a real name, or its first payload when the catalog still lists every payload under a
        placeholder name such as OBJECT A. The owner is the most common current owner among its
        payloads, as cataloged.
      </p>
    </Panel>
  );
}

/* ---- c. Coming down -------------------------------------------------------- */

function upFor(since: string, down: string): string {
  const days = daysBetween(since, down);
  if (days < 365) return `${plural(days, "day")} up`;
  return `${(Math.round((days / 365.25) * 10) / 10).toFixed(1)} years up`;
}

/** Time in orbit for a reentry row. SATCAT gives every ISS-deployed satellite the station's
    1998 launch date, so those rows count from GCAT's release date, or say where they came
    from when GCAT has none. */
function lifetime(n: StoriesReentry): string | null {
  if (vagueDate(n.date, n.decay_precision)) return null; // up to a year more or less
  if (n.deployed_from_iss) return n.released ? upFor(n.released, n.date) : "deployed from the ISS";
  return n.launched ? upFor(n.launched, n.date) : null;
}

export function ComingDown({ s }: { s: StoriesResponse }) {
  const r = s.reentries;
  const v1 = r.starlink_v1;
  const laterStarlink = Math.max(0, r.starlink - v1);
  const others = Math.max(0, r.payloads - r.starlink);
  const segs = [
    { key: "v1", n: v1, label: "Starlink V1.0", cls: "seg--signal" },
    { key: "sl", n: laterStarlink, label: "other Starlink", cls: "seg--dim" },
    { key: "other", n: others, label: "everything else", cls: "seg--muted" },
  ].filter((x) => x.n > 0);
  return (
    <Panel title="Coming down" meta={`reentries · ${r.window_days} days`}>
      <p className="story__lead">
        {r.payloads === 0
          ? `No payload reentered in the last ${r.window_days} days.`
          : `${plural(r.payloads, "payload")} reentered in the last ${r.window_days} days, and ${fmtInt(
              r.starlink,
            )} of them were Starlink satellites.`}
        {v1 > 0 ? ` ${fmtInt(v1)} were the original V1.0 design.` : ""}
      </p>
      {r.payloads > 0 ? (
        <>
          <div
            className="stackbar"
            role="img"
            aria-label={segs.map((x) => `${x.label}: ${x.n}`).join(", ")}
          >
            {segs.map((x) => (
              <span
                key={x.key}
                className={`stackbar__seg ${x.cls}`}
                style={{ flexGrow: x.n }}
                title={`${x.label}: ${fmtInt(x.n)} of ${fmtInt(r.payloads)}`}
              />
            ))}
          </div>
          <div className="legend legend--under">
            {segs.map((x) => (
              <span className="legend__item" key={x.key}>
                <span className={`legend__swatch ${x.cls}`} aria-hidden="true" />
                {x.label} <span className="num mono-hi">{fmtInt(x.n)}</span>
              </span>
            ))}
          </div>
        </>
      ) : null}
      {r.notable.length > 0 ? (
        <>
          <h3 className="story__sub">The latest reentries other than Starlink</h3>
          <ul className="downlist">
            {r.notable.map((n) => {
              const up = lifetime(n);
              return (
                <li key={n.satellite_id} className="downlist__row">
                  <span className="downlist__name">
                    <Link to={`/resolver/${n.satellite_id}`}>{n.name}</Link>
                    <span className="downlist__owner">{operatorName(n.owner)}</span>
                  </span>
                  <span className="downlist__when num">
                    {vagueDate(n.date, n.decay_precision) ?? shortDate(n.date)}
                    {up ? <span className="downlist__up">{up}</span> : null}
                  </span>
                </li>
              );
            })}
          </ul>
        </>
      ) : null}
      <p className="hint story__hint">
        Payload reentries by decay date. Starlink is a name match. The V1.0 count is
        every name that starts with &quot;Starlink V1.0&quot;, which is how GCAT names that design;
        &quot;other Starlink&quot; holds every other version.
        {r.notable.some((n) => n.deployed_from_iss)
          ? " For a satellite deployed from the ISS, the time up counts from its release from the station, as GCAT records it, because SATCAT gives these satellites the station's 1998 launch date."
          : ""}
      </p>
      <Link to="/reentries" className="story__more">
        What is predicted to come down next
      </Link>
    </Panel>
  );
}

/* ---- c2. Reentering soon -------------------------------------------------- */

const SOON_SHOWN = 8;

/** A Starlink payload, by name: the API counts counts.starlink the same way. */
function isStarlink(x: UpcomingReentry): boolean {
  return x.object_type === "PAYLOAD" && (x.name ?? "").toLowerCase().startsWith("starlink");
}

/** "a", "a and b", "a, b and c". */
export function andList(items: string[]): string {
  if (items.length < 2) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

/** The lead sentence for Space-Track's weekly 60-day predictions. */
export function soonLead(r: UpcomingReentries): string {
  if (r.pulled_at === null) return "Space-Track's weekly reentry predictions have not been pulled yet.";
  const total = r.rows.length;
  if (total === 0)
    return (
      `None of the objects in Space-Track's newest predictions is listed here for the next ${r.window_days} days. ` +
      "An object is left out when it has already come down, when its predicted date is outside that window, or when its date cannot be read."
    );
  const c = r.counts;
  const kinds = andList(
    [
      c.payload > 0 ? plural(c.payload, "payload") : "",
      c.rocket_body > 0 ? plural(c.rocket_body, "rocket body", "rocket bodies") : "",
      c.debris > 0 ? plural(c.debris, "piece of debris", "pieces of debris") : "",
      c.unknown > 0 ? plural(c.unknown, "object of unknown type", "objects of unknown type") : "",
    ].filter(Boolean),
  );
  const verb = total === 1 ? "object will reenter" : "objects will reenter";
  const until =
    r.as_of === null ? `in the next ${r.window_days} days` : `by ${longDate(coveredThrough(r), countedFrom(r))}`;
  let lead = `Space-Track predicts that ${fmtInt(total)} ${verb} ${until}: ${kinds}.`;
  if (c.starlink > 0) {
    lead +=
      c.starlink === c.payload
        ? c.payload === 1
          ? " The payload is a Starlink satellite."
          : " All of the payloads are Starlink satellites."
        : c.starlink === 1
          ? " One of the payloads is a Starlink satellite."
          : ` ${fmtInt(c.starlink)} of the payloads are Starlink satellites.`;
  }
  return lead;
}

/** The rows to list: the payloads other than Starlink (the API sends payloads first, each
    group by predicted date), or when there is none, every other object other than Starlink,
    by predicted date. Starlink payloads are only counted, in the lead. */
function soonShown(r: UpcomingReentries): { rows: UpcomingReentry[]; payloads: boolean } {
  const payloads = r.rows.filter((x) => x.object_type === "PAYLOAD" && !isStarlink(x));
  // isStarlink only matches payloads, so Starlink debris stays listed with the other debris.
  if (payloads.length > 0) return { rows: payloads.slice(0, SOON_SHOWN), payloads: true };
  const others = r.rows
    .filter((x) => !isStarlink(x))
    .sort((a, b) => a.predicted_date.localeCompare(b.predicted_date) || a.norad_id - b.norad_id);
  return { rows: others.slice(0, SOON_SHOWN), payloads: false };
}

export function ReenteringSoon({ r }: { r: UpcomingReentries }) {
  const { rows: shown, payloads } = soonShown(r);
  return (
    <Panel title="Reentering soon" meta={`${r.window_days}-day predictions`}>
      <p className="story__lead">{soonLead(r)}</p>
      {shown.length > 0 ? (
        <>
          <h3 className="story__sub">
            {payloads
              ? "The payloads expected first, other than Starlink"
              : "The objects expected first, other than Starlink"}
          </h3>
          <ul className="downlist downlist--two">
            {shown.map((x) => (
              <li key={x.norad_id} className="downlist__row">
                <span className="downlist__name">
                  {x.satellite_id !== null ? (
                    <Link to={`/resolver/${x.satellite_id}`}>{x.name ?? `NORAD ${x.norad_id}`}</Link>
                  ) : (
                    <span>{x.name ?? `NORAD ${x.norad_id}`}</span>
                  )}
                  <span className="downlist__owner">
                    {x.satellite_id !== null ? operatorName(x.owner) : "not in the catalog graph yet"}
                  </span>
                </span>
                <span className="downlist__when num">
                  {shortDate(x.predicted_date)}
                  <span className="downlist__up">predicted</span>
                </span>
              </li>
            ))}
          </ul>
        </>
      ) : null}
      <p className="hint story__hint">
        These are predictions, not reentries. {HOW_SURE} Space-Track publishes them once a week
        {r.as_of ? `, and the newest prediction in this set was issued on ${longDate(r.as_of)}` : ""}. A prediction never
        changes a decay date on this site. Starlink is a name match.
      </p>
      {r.rows.length > 0 ? (
        <Link to="/reentries" className="story__more">
          All predicted reentries, week by week
        </Link>
      ) : null}
    </Panel>
  );
}

/* ---- c3. What changed last night ------------------------------------------ */

export const FEED_NAMES: Record<ChangesFeed["source"], string> = {
  satcat: "SATCAT",
  gcat: "GCAT",
  spacetrack_decay: "Space-Track's decay messages",
};

const OBJECT_KINDS: Record<string, string> = {
  ROCKET_BODY: "rocket body",
  DEBRIS: "debris",
  UNKNOWN: "type unknown",
};

/** The catalogs are read once a day. After a night without a read the next one brings the
    changes of all the days since the read before it: the day of that one, else null. */
export function readBefore(c: ChangesResponse): string | null {
  const before = c.feeds
    .flatMap((f) => (f.since && !f.left_out ? [f.since] : []))
    .sort()
    .pop();
  return before && c.as_of && daysBetween(before, c.as_of) > 1 ? before : null;
}

export function changedTitle(c: ChangesResponse, today: string): string {
  const asOf = c.as_of ?? today;
  const before = readBefore(c);
  if (before) return `What changed since ${longDate(before, asOf)}`;
  if (daysBetween(asOf, today) <= 1) return "What changed last night";
  return `What changed on ${longDate(asOf, today)}`;
}

/** Since when these are the changes, if that is further back than the day before: a catalog did not
    answer for a day, or no build told what it said (`changes_since` in api/nights.py). */
function changesSince(c: ChangesResponse): string {
  const read = c.feeds.filter((f) => !f.left_out);
  const late = new Map<string, string[]>();
  for (const { source, since, as_of } of read) {
    if (since && daysBetween(since, as_of) > 1)
      late.set(since, [...(late.get(since) ?? []), FEED_NAMES[source]]);
  }
  const all = late.size === 1 && [...late.values()][0].length === read.length;
  const said = [...late].map(
    ([since, names]) =>
      `${all ? "" : `from ${andList(names)} `}these are the changes since ${longDate(since, c.as_of ?? undefined)}`,
  );
  return said.length > 0 ? `${said.join(", ").replace(/^./, (first) => first.toUpperCase())}.` : "";
}

/** What the reads brought, and why a catalog is left out. The page of a night has no title that
    gives the day before it (`kept`). */
export function changedLead(c: ChangesResponse, kept = false): string {
  const day = c.as_of ? longDate(c.as_of) : "";
  const parts = [
    c.cataloged.total > 0 ? plural(c.cataloged.total, "new object") : "",
    c.renamed.total > 0 ? plural(c.renamed.total, "new name") : "",
    c.status.total > 0 ? plural(c.status.total, "change of status", "changes of status") : "",
    c.reentered.total > 0
      ? `word of ${plural(c.reentered.total, "object")} that came down or broke up`
      : "",
  ].filter(Boolean);
  const told = c.feeds.filter((f) => !f.left_out).map((f) => FEED_NAMES[f.source]);
  const out: string[] = [];
  if (parts.length > 0) {
    const noCatalog = andList(told) === FEED_NAMES.spacetrack_decay;
    // a catalog whose read no build has told yet can come with a later one of another
    const days = [...new Set(c.feeds.filter((f) => !f.left_out).map((f) => f.as_of))].sort();
    const read = days.length > 1 ? andList(days.map((d) => longDate(d, c.as_of ?? undefined))) : day;
    out.push(`${noCatalog ? andList(told) : "The catalogs"} read on ${read} brought ${andList(parts)}.`);
    if (kept) out.push(changesSince(c));
  } else if (told.length > 0)
    out.push(
      `${andList(told)} brought no new object, name or status on ${day}, and nothing came down or broke up.`,
    );
  for (const f of c.feeds.filter((f) => f.left_out === "bulk"))
    out.push(
      `${FEED_NAMES[f.source]} changed ${fmtInt(f.opened)} values at once. That is a reload rather than news, so none of it is listed.`,
    );
  const others = c.feeds.filter((f) => f.left_out === "other_night");
  for (const last of new Set(others.map((f) => f.as_of))) {
    const names = others.filter((f) => f.as_of === last).map((f) => FEED_NAMES[f.source]);
    const one = names.length === 1 && names[0] !== FEED_NAMES.spacetrack_decay;
    out.push(
      `${andList(names)} ${one ? "was" : "were"} last read on ${longDate(last, c.as_of ?? undefined)}, so nothing from ${one ? "it" : "them"} is listed.`,
    );
  }
  return out.filter(Boolean).join(" ");
}

/** The reads that are compared: "GCAT (October 16)", with the one before it when that is further
    back than the day before. */
function comparedReads(c: ChangesResponse): string {
  return andList(
    c.feeds
      .filter((f) => !f.left_out)
      .map((f) => {
        const before =
          f.since && daysBetween(f.since, f.as_of) > 1
            ? `, before that ${longDate(f.since, f.as_of)}`
            : "";
        return `${FEED_NAMES[f.source]} (${longDate(f.as_of)}${before})`;
      }),
  );
}

const CHANGES_SHOWN = 5; // the rest of a list is folded: four lists of ten are long on a phone

/** "2026-289C, rocket body": payloads are what a reader expects, so only the rest is named. */
function pieceOf(r: ChangedObject): string {
  return [r.cospar_id, OBJECT_KINDS[r.object_type]].filter(Boolean).join(", ");
}

/** How many rows of a list stand open. A fold in place of a single row would save nothing. */
const unfolded = (rows: number, open: number) => (rows > open + 1 ? open : rows);

/** How many of these lists go into the left one of two columns, for the longer column to be as
    short as it can be. They keep their order, down the left and then down the right. */
export function leftColumn(heights: number[]): number {
  const longer = heights.map((_, i) => {
    const left = heights.slice(0, i + 1).reduce((a, b) => a + b, 0);
    return Math.max(left, heights.reduce((a, b) => a + b, 0) - left);
  });
  return longer.indexOf(Math.min(...longer)) + 1;
}

function ChangeList<T extends ChangedObject>({
  title,
  group,
  open,
  note,
  side,
}: {
  title: string;
  group: ChangesGroup<T>;
  /** the rows that are not folded */
  open: number;
  note: (r: T) => string;
  side: (r: T) => ReactNode;
}) {
  const { rows, total } = group;
  // Whether the rest stands open belongs to the history entry, as the place on the page does
  // (useRouteScroll): the way back from an object leads to where the reader was.
  const { key, pathname } = useLocation();
  const fold = `oei_fold ${key} ${pathname} ${title}`;
  // the note is part of the link: half a launch can be called OBJECT B, and its number tells which
  const list = (some: T[]) => (
    <ul className="downlist">
      {some.map((r) => (
        <li key={r.satellite_id} className="downlist__row">
          <Link to={`/resolver/${r.satellite_id}`} className="downlist__name">
            {r.name} <span className="downlist__owner">{note(r)}</span>
          </Link>
          <span className="downlist__when num">{side(r)}</span>
        </li>
      ))}
    </ul>
  );
  const shown = unfolded(rows.length, open);
  const folded = rows.slice(shown);
  return (
    <div>
      <h3 className="story__sub">
        {title}{" "}
        <span className="num">
          {total > rows.length ? `${rows.length} of ${fmtInt(total)}` : fmtInt(total)}
        </span>
      </h3>
      {list(rows.slice(0, shown))}
      {folded.length > 0 ? (
        <details
          key={fold}
          className="downlist__more"
          open={readSession(fold) === true}
          onToggle={(e) => writeSession(fold, e.currentTarget.open)}
        >
          <summary>
            {fmtInt(folded.length)} more<span className="sr-only">: {title}</span>
          </summary>
          {list(folded)}
        </details>
      ) : null}
    </div>
  );
}

/** The four lists of a night, and a note on what they compare. */
export function ChangeLists({ c, open }: { c: ChangesResponse; open: number }) {
  // GCAT still adds objects of the sixties
  const day = (iso: string) => shortDate(iso, c.as_of ?? undefined);
  const compared = comparedReads(c);
  const lists = [
    {
      rows: c.cataloged.rows.length,
      list: (
        <ChangeList
          key="cataloged"
          title="Newly cataloged"
          group={c.cataloged}
          open={open}
          note={pieceOf}
          side={(r) =>
            r.launched ? (
              <>
                {day(r.launched)}
                <span className="downlist__up">launched</span>
              </>
            ) : null
          }
        />
      ),
    },
    {
      rows: c.renamed.rows.length,
      list: (
        <ChangeList
          key="renamed"
          title="Renamed"
          group={c.renamed}
          open={open}
          note={(r) => `was ${r.was}`}
          side={(r) => r.cospar_id}
        />
      ),
    },
    {
      rows: c.status.rows.length,
      list: (
        <ChangeList
          key="status"
          title="Status changed"
          group={c.status}
          open={open}
          note={(r) => (r.was ? `was ${statusMeta(r.was).label.toLowerCase()}` : "no status before")}
          side={(r) => <StatusBadge status={r.status} />}
        />
      ),
    },
    {
      rows: c.reentered.rows.length,
      list: (
        // not "Reentered": some landed on the Moon. Nor "No longer in orbit": what is left of one
        // that broke up mostly still is. Its own page says which it was
        <ChangeList
          key="reentered"
          title="Came down or broke up"
          group={c.reentered}
          open={open}
          note={pieceOf}
          side={(r) => vagueDate(r.date, r.decay_precision) ?? day(r.date)}
        />
      ),
    },
  ].filter(({ rows }) => rows > 0);
  const notes = [
    compared ? `Each catalog's read is compared with an earlier one: ${compared}.` : "",
    c.cataloged.total > 0 ? "Newly cataloged means that no catalog listed the object before." : "",
    lists.length > 0
      ? "A name that changed only in case or punctuation is not listed. Payloads come first in each list."
      : "",
  ].filter(Boolean);
  // a heading and a fold are about as high as a row
  const left = leftColumn(lists.map(({ rows }) => unfolded(rows, open) + (rows > open + 1 ? 2 : 1)));
  return (
    <>
      {lists.length > 0 ? (
        <div className="changes">
          <div>{lists.slice(0, left).map(({ list }) => list)}</div>
          <div>{lists.slice(left).map(({ list }) => list)}</div>
        </div>
      ) : null}
      {/* none when every catalog was reloaded: nothing was compared then */}
      {notes.length > 0 ? <p className="hint story__hint">{notes.join(" ")}</p> : null}
    </>
  );
}

/** What the newest catalog reads changed on this site (api/routers/changes.py). `today` is a
    prop for the tests. */
export function WhatChanged({
  c,
  today = new Date().toISOString().slice(0, 10),
}: {
  c: ChangesResponse;
  today?: string;
}) {
  return (
    <Panel title={changedTitle(c, today)} meta="newest catalog reads">
      <p className="story__lead">{changedLead(c)}</p>
      <ChangeLists c={c} open={CHANGES_SHOWN} />
      <Link to="/changes" className="story__more">
        Every night, with all its objects
      </Link>
    </Panel>
  );
}

/* ---- d. The constellation race -------------------------------------------- */

function MiniSeries({
  series,
  label,
}: {
  series: { month: string; in_orbit: number }[];
  label: string;
}) {
  const [ref, W] = useWidth<HTMLDivElement>();
  const H = 70;
  const mT = 8;
  const mB = 4;
  const pad = 6;
  const max = Math.max(1, ...series.map((p) => p.in_orbit));
  const n = series.length;
  const x = (i: number) => pad + (n > 1 ? (i / (n - 1)) * (W - 2 * pad) : 0);
  const y = (v: number) => mT + (H - mT - mB) * (1 - v / max);
  const line = series.map((p, i) => `${i ? "L" : "M"}${x(i)},${y(p.in_orbit)}`).join("");
  const area = n ? `${line}L${x(n - 1)},${y(0)}L${x(0)},${y(0)}Z` : "";
  const last = series[n - 1];
  const step = n > 1 ? (W - 2 * pad) / (n - 1) : W;
  return (
    <div ref={ref} className="race__chart">
      {W > 0 && n > 0 ? (
        <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
          <line x1={0} x2={W} y1={y(0)} y2={y(0)} className="story-chart__axis" />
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
            cx={x(n - 1)}
            cy={y(last.in_orbit)}
            r={4}
            fill="var(--signal)"
            stroke="var(--surface)"
            strokeWidth={2}
          />
          {series.map((p, i) => (
            <rect
              key={p.month}
              x={x(i) - step / 2}
              y={0}
              width={step}
              height={H}
              fill="transparent"
              className="story-chart__hit"
            >
              <title>{`${monthYear(p.month)}: ${fmtInt(p.in_orbit)} in orbit`}</title>
            </rect>
          ))}
        </svg>
      ) : null}
    </div>
  );
}

export function ConstellationRace({ s }: { s: StoriesResponse }) {
  const a = s.attribution;
  const through = a.complete_through;
  const withEnd = s.constellations
    .map((c) => ({ c, end: c.series.length ? c.series[c.series.length - 1].in_orbit : 0 }))
    .sort((p, q) => q.end - p.end);
  const [first, second] = withEnd;
  const rest = withEnd.slice(1).sort((p, q) => q.c.added_12m - p.c.added_12m);
  const fastest = rest[0];
  const name = (key: string) => CONSTELLATION_NAMES[key]?.name ?? key;

  let lead = "Company attribution is incomplete for every month scanned, so no lines are drawn.";
  if (through && first) {
    const ratio = second && second.end > 0 ? Math.round(first.end / second.end) : null;
    lead =
      `${name(first.c.key)} had ${fmtInt(first.end)} payloads in orbit at the end of ${monthYear(
        through,
      )}` +
      (ratio && ratio >= 2 && second
        ? `, ${fmtInt(ratio)} times as many as ${name(second.c.key)}, the next largest.`
        : ".") +
      (fastest && fastest.c.added_12m > 0
        ? ` Of the others, ${name(fastest.c.key)} added the most: ${plural(
            fastest.c.added_12m,
            "payload",
          )} launched in the 12 months to ${monthYear(through)}.`
        : "");
  }

  return (
    <Panel title="The constellation race" meta="payloads in orbit · month-end">
      <p className="story__lead">{lead}</p>
      <div className="race">
        {s.constellations.map((c) => {
          const names = CONSTELLATION_NAMES[c.key] ?? { name: c.key, owner: c.operator };
          const end = c.series.length ? c.series[c.series.length - 1] : null;
          const start = c.series[0];
          return (
            <div key={c.key} className="race__card">
              <div className="race__head">
                <span className="race__name">{names.name}</span>
                <span className="race__owner">{names.owner}</span>
              </div>
              <span className="race__value num">{end ? fmtInt(end.in_orbit) : "no data"}</span>
              <span className="race__sub">
                {end
                  ? `in orbit, end of ${monthAbbr(end.month)} ${end.month.slice(0, 4)}`
                  : "no attributed month yet"}
              </span>
              {end ? (
                <span className="race__sub">
                  <span className="num mono-hi">+{fmtInt(c.added_12m)}</span> launched in 12
                  months
                </span>
              ) : null}
              <MiniSeries
                series={c.series}
                label={
                  start && end
                    ? `${names.name}: ${fmtInt(start.in_orbit)} in orbit at the end of ${monthYear(
                        start.month,
                      )}, ${fmtInt(end.in_orbit)} at the end of ${monthYear(end.month)}.`
                    : `${names.name}: no series`
                }
              />
              {start && end ? (
                // month and full year: "Jul 24" read as a day of the month next to the launch
                // dates above
                <div className="race__axis num">
                  <span>
                    {monthAbbr(start.month)} {start.month.slice(0, 4)}
                  </span>
                  <span>
                    {monthAbbr(end.month)} {end.month.slice(0, 4)}
                  </span>
                </div>
              ) : null}
              <span className="race__today">
                today, with a company owner: <span className="num">{fmtInt(c.in_orbit_now)}</span>
              </span>
            </div>
          );
        })}
      </div>
      <p className="hint story__hint">
        Counted by current owner, so Starlink is every SpaceX payload and OneWeb includes
        Eutelsat&apos;s other satellites. <Link to="/starlink">The Starlink page</Link> counts by
        name, through the latest catalog update. Amazon Leo is the network that was called Project
        Kuiper until November 2025. Each chart has its own vertical scale, starting at zero.
        {through && a.since && a.pending_payloads > 0
          ? ` ${plural(a.pending_payloads, "payload")} launched since ${longDate(
              a.since,
              s.as_of,
            )} still carry only a country or placeholder code as owner, or no owner yet, so these lines stop at ${monthYear(
              through,
            )} and the counts for today leave those payloads out.`
          : ""}
      </p>
    </Panel>
  );
}

/* ---- e. Who owns the active fleet ----------------------------------------- */

export function FleetShare({ s }: { s: StoriesResponse }) {
  const f = s.active_fleet;
  const [lead, ...next] = f.top;
  const nextSum = next.reduce((n, t) => n + t.n, 0);
  const pct = (n: number) => (f.total ? (100 * n) / f.total : 0);
  const rows = [
    ...f.top.map((t) => ({ key: t.operator, name: operatorName(t.operator), n: t.n, cls: "" })),
    {
      key: "country",
      name: "Owner cataloged only as a country or placeholder, or none yet",
      n: f.country_only,
      cls: "share__fill--hatch",
    },
    { key: "other", name: "Everyone else", n: f.other, cls: "share__fill--muted" },
  ];
  return (
    <Panel title="Who owns the active fleet" meta="active payloads by owner">
      <p className="story__lead">
        {lead
          ? `${operatorName(lead.operator)} owns ${fmtPct(lead.pct)} of the ${fmtInt(
              f.total,
            )} active payloads.` +
            (next.length
              ? ` The next ${next.length === 5 ? "five" : fmtInt(next.length)} owners together hold ${fmtInt(nextSum)}.`
              : "")
          : "No active payloads are on record."}
      </p>
      <div className="share">
        {rows.map((r) => (
          <div key={r.key} className="share__row" title={`${r.name}: ${fmtInt(r.n)} active payloads`}>
            <span className="share__name">{r.name}</span>
            <span className="share__val num">
              {fmtInt(r.n)}
              <span className="share__pct"> · {fmtPct(pct(r.n))}</span>
            </span>
            <span className="share__track" aria-hidden="true">
              <span
                className={`share__fill ${r.cls}`}
                style={{ width: `${Math.max(0.4, pct(r.n))}%` }}
              />
            </span>
          </div>
        ))}
      </div>
      <p className="hint story__hint">
        These are the payloads whose latest status is ACTIVE, counted by current owner. The
        country or placeholder row holds payloads that could be matched only to a SATCAT owner
        code, which is usually a country and sometimes a placeholder such as To Be Determined. It
        also holds payloads with no owner on record yet, including recent launches that are still
        awaiting company attribution.
      </p>
    </Panel>
  );
}

/* ---- f. Space weather headline --------------------------------------------- */

/** The storm sentence, then the series' largest one-day fall. That fall is not called a drag
    day: Starlink makes up most of the element pairs and its station keeping moves the median
    too (on 2026-10-12 it rose 23 m on a quiet day and fell 28 m the next, which is what the
    API's worst_drag_day picked), so the sentence states the size and the day only. */
export function weatherLead(s: StoriesResponse, env: EnvironmentResponse | null): string {
  const parts = [stormSentence(s)];
  const w = env?.worst_drag_day;
  if (w && w.median_dsma_m !== null && w.median_dsma_m < 0) {
    parts.push(
      `The largest one-day fall in the median LEO orbit over the last 60 days was ${fmtInt(
        Math.round(Math.abs(w.median_dsma_m)),
      )} meters, on ${longDate(w.day, s.as_of)}.`,
    );
  }
  return parts.join(" ");
}

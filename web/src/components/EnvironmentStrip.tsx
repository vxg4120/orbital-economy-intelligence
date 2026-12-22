import { useId } from "react";
import type { EnvironmentResponse, EnvironmentRow } from "../api/types";
import { useWidth } from "../hooks/useWidth";
import { fmtInt } from "../lib/format";

/** CelesTrak's daily and monthly predictions. The day's Kp and storm level are expected then,
 *  not observed. */
const isForecast = (r: EnvironmentRow) => r.f107_data_type === "PRD" || r.f107_data_type === "PRM";

/** The storm days whose level is written under the bar. A day is four to eight pixels wide and
 *  "G1" fifteen, so of two storms side by side only the stronger is labelled; the colour and the
 *  tooltip mark both. */
export function labelledStorms(days: EnvironmentRow[], slot: number): Set<string> {
  const at: number[] = [];
  const shown = new Set<string>();
  days
    .map((r, i) => ({ r, i }))
    .filter(({ r }) => r.storm_level)
    .sort((a, b) => (b.r.kp_max ?? 0) - (a.r.kp_max ?? 0))
    .forEach(({ r, i }) => {
      if (at.some((other) => Math.abs(other - i) * slot < 18)) return;
      at.push(i);
      shown.add(r.day);
    });
  return shown;
}

/** The drag environment: daily fleet-median SMA change as downward bars (the atmosphere
 *  taking meters off ~15k LEO orbits), storm days brighter and outlined (the amber is the
 *  cross-source conflict hue on this route, so a storm does not wear it), and the days ahead as
 *  a hatched band without bars, since nothing has been measured for them.
 *  Hand-rolled SVG rather than the chart library: the series is one value per day and the
 *  terminal aesthetic wants bars, a zero line, and nothing else. */
export function EnvironmentStrip({ env }: { env: EnvironmentResponse }) {
  const hatch = useId().replace(/:/g, "");
  const [ref, width] = useWidth<HTMLDivElement>();
  // Every day keeps its slot on the axis, so a storm day with no median (too few observed
  // satellites) is a gap with its storm label, not a day that silently vanishes.
  const days = env.rows;
  const observed = days.filter((r) => r.median_dsma_m !== null);
  const ahead = days.filter((r) => r.median_dsma_m === null && isForecast(r)).length;
  const latest = env.latest_observed;
  const worst = env.worst_drag_day;
  // the fall is always measured; the storm beside it may still be a forecast
  const worstStorm = days.some((r) => r.day === worst?.day && isForecast(r))
    ? null
    : worst?.storm_level;
  // NOAA's bands for the day's peak Kp: 5 is the first storm level (G1), 4 is "active", 3
  // "unsettled", below that quiet. Every day without a storm level used to read "quiet",
  // a Kp 4.3 day included.
  const kp = latest?.kp_max;
  const band =
    kp == null ? "" : kp >= 5 ? "storm" : kp >= 4 ? "active" : kp >= 3 ? "unsettled" : "quiet";

  const W = width || 640; // until the box has been measured
  const H = 98;
  const zeroY = 18; // room above the zero line for the rare positive median
  const roomBelow = H - zeroY - 16;
  const roomAbove = zeroY - 2;
  const maxDrop = Math.max(20, ...observed.map((r) => Math.abs(r.median_dsma_m ?? 0)));
  const slot = days.length > 0 ? (W - 4) / days.length : 10;
  const barW = Math.min(14, slot);
  const labelled = labelledStorms(days, slot);

  return (
    <div ref={ref}>
      {/* three cells, so the row has no blank fourth column */}
      <div className="grid grid--3">
        <StatCell
          label="Geomagnetic (latest observed)"
          value={latest ? `Kp ${latest.kp_max ?? "?"}` : "no data"}
          sub={
            latest?.storm_level
              ? `${latest.storm_level} storm · Ap peak ${latest.ap_max ?? "?"} · ${latest.day}`
              : latest
                ? [band, `Ap ${latest.ap_avg ?? "?"}`, latest.day].filter(Boolean).join(" · ")
                : ""
          }
        />
        <StatCell
          label="Solar flux F10.7 (81-day)"
          value={latest?.f107_obs_center81 != null ? `${latest.f107_obs_center81} sfu` : "no data"}
          sub={latest?.f107_obs != null ? `daily ${latest.f107_obs} sfu` : ""}
        />
        <StatCell
          label="Largest one-day fall shown"
          value={worst?.median_dsma_m != null ? `${worst.median_dsma_m} m/day` : "no data"}
          sub={
            worst
              ? `${worst.day}${worstStorm ? ` · ${worstStorm} storm` : ""} · median of ${fmtInt(worst.sats_observed ?? 0)} sats`
              : ""
          }
        />
      </div>

      {observed.length > 0 ? (
        <svg
          viewBox={`0 0 ${W} ${H}`}
          width={W}
          height={H}
          role="img"
          aria-label={
            "Daily fleet-median semi-major-axis change, storm days highlighted." +
            (ahead > 0
              ? ` ${ahead} ${ahead === 1 ? "day is" : "days are"} a forecast, with nothing measured yet.`
              : "")
          }
          style={{ display: "block", marginTop: 8, maxWidth: "100%" }}
        >
          {ahead > 0 ? (
            <defs>
              <pattern
                id={hatch}
                width={5}
                height={5}
                patternUnits="userSpaceOnUse"
                patternTransform="rotate(45)"
              >
                <rect width={5} height={5} fill="var(--surface-3)" />
                <line x1={0} y1={0} x2={0} y2={5} stroke="var(--ink-ghost)" strokeWidth={1} />
              </pattern>
            </defs>
          ) : null}
          <line x1={0} y1={zeroY} x2={W} y2={zeroY} stroke="var(--rule)" strokeWidth={1} />
          {days.map((r, i) => {
            const x = 2 + i * slot;
            const v = r.median_dsma_m;
            const forecast = isForecast(r);
            const storm = r.storm_level !== null && !forecast;
            const stormNote = r.storm_level
              ? ` (${forecast ? "forecast: " : ""}${r.storm_level} storm, Kp ${r.kp_max})`
              : "";
            let mark;
            if (v === null && forecast) {
              // the whole slot, so the days ahead join into one band
              mark = (
                <rect
                  x={x}
                  y={0}
                  width={slot}
                  height={H - 14}
                  fill={`url(#${hatch})`}
                  shapeRendering="crispEdges"
                >
                  <title>
                    {`${r.day}: forecast` +
                      (r.storm_level ? `, ${r.storm_level} storm` : "") +
                      (r.kp_max !== null ? `, Kp ${r.kp_max}` : "")}
                  </title>
                </rect>
              );
            } else if (v === null) {
              // no median that day: a hairline tick on the zero line, labelled if it stormed
              mark = (
                <rect
                  x={x}
                  y={zeroY - 1}
                  width={Math.max(2, barW - 2)}
                  height={2}
                  fill={storm ? "var(--signal)" : "var(--rule-2)"}
                  opacity={0.8}
                >
                  <title>{`${r.day}: no fleet median${stormNote}`}</title>
                </rect>
              );
            } else {
              // a drop scales to the room below the zero line; a rise (rare, small) to the room
              // above it, and never past the top edge
              const h =
                v <= 0
                  ? (Math.abs(v) / maxDrop) * roomBelow
                  : Math.min(roomAbove, (v / maxDrop) * roomBelow);
              mark = (
                <rect
                  x={x}
                  y={v <= 0 ? zeroY : zeroY - h}
                  width={Math.max(2, barW - 2)}
                  height={Math.max(1, h)}
                  fill={storm ? "var(--signal)" : "var(--signal-dim)"}
                  stroke={storm ? "var(--ink-dim)" : "none"}
                  opacity={storm ? 0.95 : 0.65}
                >
                  <title>{`${r.day}: ${v} m/day${stormNote}`}</title>
                </rect>
              );
            }
            return (
              <g key={r.day}>
                {mark}
                {labelled.has(r.day) ? (
                  <text
                    // half a label's width from the edges, for a storm on the first or the last day
                    x={Math.min(W - 8, Math.max(8, x + barW / 2))}
                    y={H - 2}
                    textAnchor="middle"
                    fontSize={10}
                    fontStyle={forecast ? "italic" : undefined}
                    fill={forecast ? "var(--ink-faint)" : "var(--ink-dim)"}
                  >
                    {r.storm_level}
                  </text>
                ) : null}
              </g>
            );
          })}
        </svg>
      ) : null}
      {observed.length > 0 && ahead > 0 ? (
        <div className="legend legend--under">
          <span className="legend__item">
            <span className="legend__swatch legend__swatch--ahead" aria-hidden="true" />
            forecast, nothing measured yet
          </span>
        </div>
      ) : null}
    </div>
  );
}

function StatCell({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div>
      <span className="label">{label}</span>
      <div className="mono-hi" style={{ fontSize: 18, marginTop: 2 }}>{value}</div>
      {sub ? <div className="hint">{sub}</div> : null}
    </div>
  );
}

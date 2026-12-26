import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { CongestionBin, FullShell } from "../api/types";
import { fmtInt, fmtPct } from "../lib/format";
import { operatorName, plural } from "../lib/stories";
import { useWidth } from "../hooks/useWidth";

/* The theme's sequential ramp: near zero recedes to the surface, and density climbs from there (on
   paper from pale to dark). Buckets are log-scaled because orbital shells are heavily skewed (one
   Starlink band dwarfs everything). */
const RAMP = [1, 2, 3, 4, 5, 6].map((step) => `var(--seq-${step})`);
const EMPTY = "var(--seq-0)";
const ALT_STEP = 50;
const INC_STEP = 5;
const INC_MAX = 180;
/** The room that the box beside the pointer needs. */
const TIP_W = 150;
const TIP_H = 84;

interface HoverCell {
  altLow: number;
  incLow: number;
  count: number;
  x: number;
  y: number;
}

interface Props {
  bins: CongestionBin[];
  /** The shells to name beside the map; those above maxAltKm are left out. */
  fullest?: FullShell[];
  maxAltKm?: number;
  /** Cell width when the panel has room; a narrower panel shrinks the cells (never under 6px). */
  cellW?: number;
  cellH?: number;
}

function bucket(count: number, max: number): number {
  if (count <= 0) return -1;
  const t = Math.log(count + 1) / Math.log(max + 1);
  return Math.min(RAMP.length - 1, Math.max(0, Math.ceil(t * RAMP.length) - 1));
}

export function CongestionHeatmap({ bins, fullest = [], maxAltKm = 2000, cellW: maxCellW = 13, cellH = 9 }: Props) {
  const [hover, setHover] = useState<HoverCell | null>(null);
  // the shell whose row the pointer is on
  const [marked, setMarked] = useState<FullShell | null>(null);
  const named = fullest.filter((s) => s.alt_bin_km < maxAltKm);
  // the plot is sized from its container (like LaunchTempo): on a phone the whole 0-180° axis
  // fits the panel instead of a third of it hiding past an undiscoverable drag. The designed
  // cell width is the ceiling, so a wide panel keeps the near-square cells rather than
  // stretching them into dashes; a plot that still overflows (even 6px cells need 270px) marks
  // its scroller for the edge fade (theme.css .heatmap__plot.is-scroll)
  const [ref, W] = useWidth<HTMLDivElement>();

  const { lookup, maxCount, total } = useMemo(() => {
    const map = new Map<string, number>();
    let mx = 0;
    let sum = 0;
    for (const b of bins) {
      if (b.alt_bin_km >= maxAltKm) continue;
      map.set(`${b.alt_bin_km}:${b.inc_bin_deg}`, b.object_count);
      sum += b.object_count;
      if (b.object_count > mx) mx = b.object_count;
    }
    return { lookup: map, maxCount: mx, total: sum };
  }, [bins, maxAltKm]);

  const rows = Math.round(maxAltKm / ALT_STEP);
  const cols = Math.round(INC_MAX / INC_STEP);
  const mL = 50; // the axis title, and four figures beside it
  const mT = 6;
  const mB = 36;
  const mR = 14; // half of the last label, "180", hangs over the plot's edge
  const cellW = Math.max(6, Math.min(maxCellW, Math.floor((W - mL - mR) / cols)));
  const plotW = cols * cellW;
  const plotH = rows * cellH;
  const w = mL + plotW + mR;
  const h = mT + plotH + mB;
  // W is 0 until the first measurement, which lands before paint
  const scrolls = W > 0 && w > W;

  const xTicks = [0, 30, 60, 90, 120, 150, 180];
  const yTicks: number[] = [];
  for (let a = 0; a <= maxAltKm; a += 500) yTicks.push(a);

  const cells: React.ReactNode[] = [];
  for (let i = 0; i < rows; i++) {
    const altLow = maxAltKm - (i + 1) * ALT_STEP;
    const y = mT + i * cellH;
    for (let j = 0; j < cols; j++) {
      const incLow = j * INC_STEP;
      const x = mL + j * cellW;
      const count = lookup.get(`${altLow}:${incLow}`) ?? 0;
      const b = bucket(count, maxCount);
      const fill = b < 0 ? EMPTY : RAMP[b];
      const isHover =
        (hover?.altLow === altLow && hover?.incLow === incLow) ||
        (marked?.alt_bin_km === altLow && marked?.inc_bin_deg === incLow);
      cells.push(
        <rect
          key={`${i}-${j}`}
          className={`hm-cell${isHover ? " is-hover" : ""}`}
          x={x}
          y={y}
          width={cellW}
          height={cellH}
          fill={fill}
          onMouseEnter={(e) =>
            setHover({ altLow, incLow, count, x: e.clientX, y: e.clientY })
          }
          onMouseMove={(e) =>
            setHover({ altLow, incLow, count, x: e.clientX, y: e.clientY })
          }
          onMouseLeave={() => setHover(null)}
        >
          {/* the count as text too, for the keyboard, the screen reader and a touch screen */}
          <title>{`${altLow}–${altLow + ALT_STEP} km · ${incLow}–${incLow + INC_STEP}° · ${plural(count, "object")}`}</title>
        </rect>,
      );
    }
  }

  return (
    <div className="heatmap">
      <div className="heatmap__body">
        <div className={`heatmap__plot${scrolls ? " is-scroll" : ""}`} ref={ref}>
          <svg
            className="hm-svg"
            width={w}
            height={h}
            viewBox={`0 0 ${w} ${h}`}
            role="img"
            aria-label="Orbital congestion by altitude and inclination"
          >
            {/* y ticks + labels */}
            {yTicks.map((a) => {
              const y = mT + (rows - a / ALT_STEP) * cellH;
              return (
                <text key={a} className="hm-axis-label" x={mL - 6} y={y + 3} textAnchor="end">
                  {a}
                </text>
              );
            })}
            {/* x ticks + labels */}
            {xTicks.map((d) => (
              <text
                key={d}
                className="hm-axis-label"
                x={mL + (d / INC_STEP) * cellW}
                y={mT + plotH + 14}
                textAnchor="middle"
              >
                {d}
              </text>
            ))}
            {cells}
            {/* axis titles */}
            <text className="hm-axis-title" x={mL + plotW / 2} y={h - 4} textAnchor="middle">
              Inclination (°)
            </text>
            <text
              className="hm-axis-title"
              x={10}
              y={mT + plotH / 2}
              textAnchor="middle"
              transform={`rotate(-90 10 ${mT + plotH / 2})`}
            >
              Altitude (km)
            </text>
          </svg>
        </div>

        {named.length > 0 ? (
          <div className="shells">
            <h3 className="shells__title">The fullest shells</h3>
            <ol className="shells__list">
              {named.map((s) => (
                <li
                  key={`${s.alt_bin_km}:${s.inc_bin_deg}`}
                  className="shells__row"
                  onMouseEnter={() => setMarked(s)}
                  onMouseLeave={() => setMarked(null)}
                >
                  <span className="shells__where">
                    {s.alt_bin_km} to {s.alt_bin_km + ALT_STEP} km, {s.inc_bin_deg} to {s.inc_bin_deg + INC_STEP}°
                  </span>
                  <span className="shells__n num">{fmtInt(s.object_count)}</span>
                  <span className="shells__who">
                    {s.operator_id !== null && s.operator_objects !== null ? (
                      <>
                        <Link to={`/operators/${s.operator_id}`}>{operatorName(s.operator_name)}</Link>{" "}
                        {s.operator_objects === s.object_count ? "owns all of them" : `owns ${fmtInt(s.operator_objects)}`}
                      </>
                    ) : (
                      "no owner on record"
                    )}
                  </span>
                </li>
              ))}
            </ol>
            <p className="hint">
              Together they hold {fmtPct((100 * named.reduce((a, s) => a + s.object_count, 0)) / total)} of the{" "}
              {fmtInt(total)} objects on this map.
            </p>
          </div>
        ) : null}
      </div>

      <div className="hm-foot">
        <span className="hint">
          Each cell is a shell of {ALT_STEP} km by {INC_STEP}°, and {fmtInt(lookup.size)} of the{" "}
          {fmtInt(rows * cols)} hold objects.
        </span>
        <div className="hm-legend">
          <span className="hm-legend__label">1</span>
          <div className="hm-legend__ramp">
            {RAMP.map((c) => (
              <span key={c} className="hm-legend__swatch" style={{ background: c }} />
            ))}
          </div>
          <span className="hm-legend__label">{fmtInt(maxCount)} objects (log)</span>
        </div>
      </div>

      {hover ? (
        // on one line, and kept inside the screen: at the right edge of a phone it was cut off
        <div
          className="hm-tip"
          style={{
            left: Math.min(hover.x + 14, window.innerWidth - TIP_W),
            top: Math.min(hover.y + 14, window.innerHeight - TIP_H),
            whiteSpace: "nowrap",
          }}
        >
          <div>
            <span className="hm-tip__k">alt </span>
            <span className="hm-tip__v">
              {hover.altLow}–{hover.altLow + ALT_STEP} km
            </span>
          </div>
          <div>
            <span className="hm-tip__k">inc </span>
            <span className="hm-tip__v">
              {hover.incLow}–{hover.incLow + INC_STEP}°
            </span>
          </div>
          <div>
            <span className="hm-tip__k">objects </span>
            <span className="hm-tip__v">{hover.count > 0 ? fmtInt(hover.count) : "0"}</span>
          </div>
        </div>
      ) : null}
    </div>
  );
}

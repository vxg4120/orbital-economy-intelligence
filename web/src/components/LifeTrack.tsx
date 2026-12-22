import { useMemo } from "react";
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { LifeTrack as LifeTrackData } from "../api/types";
import { fmtInt, fmtNum } from "../lib/format";
import { plural, shortDate } from "../lib/stories";
import { EmptyState } from "./States";

const SIGNAL = "var(--signal)";
const GRID = "var(--rule)";
const EARTH_RADIUS_KM = 6378.137; // sma is a radius; subtract to plot it on the altitude axis
/** The compact chart's height, so a slot held for it while it loads is the same size. */
export const LIFETRACK_COMPACT_H = 220;

interface Row {
  day: string;
  smaAlt: number | null; // sma expressed as altitude, so it sits inside the perigee..apogee band
  sma: number | null; // raw semi-major axis (radius), shown in the tooltip
  perigee: number | null;
  apogee: number | null;
  band: [number, number] | null;
  elsets: number;
}

/** MMM'YY from an ISO date (mono, terse — the instrument look). */
function fmtMonth(iso: string): string {
  const d = new Date(iso + "T00:00:00Z");
  if (Number.isNaN(d.getTime())) return iso;
  const mon = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][
    d.getUTCMonth()
  ];
  return `${mon}'${String(d.getUTCFullYear()).slice(2)}`;
}

/** Even steps of 1, 2 or 5 times a power of ten, two to four of them, that hold every altitude
    from `lo` to `hi`. A satellite that keeps its orbit gets no less than 4 km of scale, so that
    its station keeping does not look like a fall. */
export function altitudeTicks(lo: number, hi: number): number[] {
  const half = Math.max(hi - lo, 4) / 2;
  const raw = (2 * half) / 3;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw - 1e-9)!;
  const first = Math.floor(((lo + hi) / 2 - half) / step);
  const last = Math.ceil(((lo + hi) / 2 + half) / step);
  return Array.from({ length: last - first + 1 }, (_, i) => (first + i) * step);
}

/** Which days the axis names, and how. A track over more than three months names each month once,
    at its first day on record; evenly spaced labels printed "Aug'25" two and three times in a row.
    A shorter one names days, and the chart picks as many as fit. */
export function dayLabels(days: string[]): { ticks?: string[]; label: (iso: string) => string } {
  const months = days.filter((d, i) => i === 0 || d.slice(0, 7) !== days[i - 1].slice(0, 7));
  return months.length > 3 ? { ticks: months, label: fmtMonth } : { label: shortDate };
}

/** LifeTrack: one satellite's daily orbit history. The semi-major axis (signal line) rides inside a
    faint perigee..apogee band; a plateau then a clean break into decay is the "physics knows before
    the catalog" story made visible. Altitude framing (sma minus Earth radius) puts the line and the
    band on one scale. */
export function LifeTrack({
  data,
  variant = "full",
}: {
  data: LifeTrackData;
  variant?: "compact" | "full";
}) {
  const { rows, ticks, days } = useMemo(() => {
    const rows: Row[] = data.points.map((p) => ({
      day: p.day,
      smaAlt: p.sma_km !== null ? p.sma_km - EARTH_RADIUS_KM : null,
      sma: p.sma_km,
      perigee: p.perigee_km,
      apogee: p.apogee_km,
      band: p.perigee_km !== null && p.apogee_km !== null ? [p.perigee_km, p.apogee_km] : null,
      elsets: p.elsets,
    }));
    let lo = Infinity;
    let hi = -Infinity;
    for (const r of rows) {
      for (const v of [r.smaAlt, r.perigee, r.apogee]) {
        if (v !== null) {
          if (v < lo) lo = v;
          if (v > hi) hi = v;
        }
      }
    }
    const ticks = Number.isFinite(lo) ? altitudeTicks(lo, hi) : [0, 1];
    return { rows, ticks, days: dayLabels(rows.map((r) => r.day)) };
  }, [data.points]);

  if (rows.length === 0) {
    return (
      <EmptyState
        title="no element-set history"
        message="No daily orbit series on record for this object."
      />
    );
  }

  const height = variant === "compact" ? LIFETRACK_COMPACT_H : 360;

  return (
    <div className="lifetrack">
      <ResponsiveContainer width="100%" height={height}>
        <ComposedChart data={rows} margin={{ top: 8, right: 14, bottom: 4, left: 4 }}>
          <CartesianGrid vertical={false} stroke={GRID} strokeDasharray="2 3" />
          <XAxis
            dataKey="day"
            ticks={days.ticks}
            tickFormatter={days.label}
            tickLine={false}
            axisLine={{ stroke: GRID }}
            minTickGap={variant === "compact" ? 44 : 60}
            tick={{ fontSize: 10 }}
          />
          <YAxis
            domain={[ticks[0], ticks[ticks.length - 1]]}
            ticks={ticks}
            width={46}
            tickLine={false}
            axisLine={false}
            tick={{ fontSize: 10 }}
            tickFormatter={fmtInt}
          />
          <Tooltip
            isAnimationActive={false}
            cursor={{ stroke: SIGNAL, strokeWidth: 1, strokeOpacity: 0.4 }}
            content={({ active, payload }) => {
              if (!active || !payload || payload.length === 0) return null;
              const r = payload[0].payload as Row;
              return (
                <div className="hm-tip" style={{ position: "static" }}>
                  <div className="lifetrack__tipday num">{r.day}</div>
                  <TipRow k="mean altitude" v={`${fmtNum(r.smaAlt, 1)} km`} />
                  <TipRow k="perigee" v={`${fmtNum(r.perigee, 1)} km`} />
                  <TipRow k="apogee" v={`${fmtNum(r.apogee, 1)} km`} />
                  <TipRow k="semi-major axis" v={`${fmtNum(r.sma, 1)} km`} />
                  <TipRow k="element sets" v={String(r.elsets)} />
                </div>
              );
            }}
          />
          <Area
            dataKey="band"
            stroke="none"
            fill={SIGNAL}
            fillOpacity={0.12}
            isAnimationActive={false}
            connectNulls
            activeDot={false}
            legendType="none"
          />
          <Line
            dataKey="smaAlt"
            stroke={SIGNAL}
            strokeWidth={1.5}
            // a line needs two days: the only one there is gets a dot, or the chart is empty
            dot={rows.length === 1}
            isAnimationActive={false}
            connectNulls
          />
        </ComposedChart>
      </ResponsiveContainer>
      <LifeTrackFoot
        right={
          (data.norad_id !== null ? `NORAD ${data.norad_id} · ` : "") +
          `${plural(data.span_days, "day")} · ${plural(data.points.length, "point")}`
        }
      />
    </div>
  );
}

/** The legend line under the chart. The Review case renders the same block under its loading
    placeholder, so the slot is the chart plus this line at every width: on phones the two spans
    wrap onto separate lines, and a constant allowance for the foot would fall short there. */
export function LifeTrackFoot({ right }: { right: string }) {
  return (
    <div className="lifetrack__foot">
      <span className="hint">mean altitude in km · shaded from perigee to apogee</span>
      <span className="hint num">{right}</span>
    </div>
  );
}

function TipRow({ k, v }: { k: string; v: string }) {
  return (
    <div>
      <span className="hm-tip__k">{k} </span>
      <span className="hm-tip__v">{v}</span>
    </div>
  );
}

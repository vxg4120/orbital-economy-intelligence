import { useEffect, useMemo, useState, type MouseEvent } from "react";
import type { LifeTrack as LifeTrackData } from "../api/types";
import { useWidth } from "../hooks/useWidth";
import { DASH, fmtInt, fmtNum } from "../lib/format";
import { daysBetween, fullDate, monthAbbr, plural, shortDate } from "../lib/stories";
import { EmptyState } from "./States";

const EARTH_RADIUS_KM = 6378.137; // sma is a radius; subtract to plot it on the altitude axis
/** The compact chart's height, so a slot held for it while it loads is the same size. */
export const LIFETRACK_COMPACT_H = 220;
const FULL_H = 360;
/** Around the plot: the altitudes stand on its left, the months under it. "35,790" fits there, and
    the altitudes of a craft that goes farther get more room. */
const EDGE = { top: 8, right: 14, bottom: 34, left: 50 };
/** The most that a character of the axes takes. */
const CHAR_W = 7;
/** The room that the box with a day's numbers needs. */
const TIP = { w: 214, h: 136 };

interface Row {
  day: string;
  smaAlt: number | null; // sma expressed as altitude, so it sits inside the perigee..apogee band
  sma: number | null; // raw semi-major axis (radius), shown in the tooltip
  perigee: number | null;
  apogee: number | null;
  elsets: number;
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

const DAY_MS = 86_400_000;
const isoDay = (ms: number) => new Date(ms).toISOString().slice(0, 10);

/** The days that the axis names, no more than `most` of them: the first of every month, of every
    second or third one and so on, or for a track of less than three months some days of it. */
export function dayTicks(first: string, last: string, most: number): { day: string; label: string }[] {
  const [y, m] = first.split("-").map(Number);
  const starts: { day: string; n: number }[] = [];
  for (let i = 0; ; i++) {
    const day = isoDay(Date.UTC(y, m - 1 + i, 1));
    if (day > last) break;
    if (day >= first) starts.push({ day, n: y * 12 + m - 1 + i });
  }
  if (starts.length >= 3) {
    for (const step of [1, 2, 3, 6, 12, 24, 60, 120]) {
      const kept = starts.filter(({ n }) => n % step === 0);
      if (kept.length <= most)
        return kept.map(({ day }) => ({ day, label: `${monthAbbr(day)}'${day.slice(2, 4)}` }));
    }
  }
  const span = daysBetween(first, last);
  const step = [1, 2, 5, 10, 15, 20, 30, 45, 90].find((s) => span / s + 1 <= most) ?? span + 1;
  return Array.from({ length: Math.floor(span / step) + 1 }, (_, i) => {
    const day = isoDay(Date.parse(first) + i * step * DAY_MS);
    return { day, label: shortDate(day) };
  });
}

/** Where the box with a day's numbers goes: right of the day's line, left of it where the chart
    ends, and over it on a chart too narrow for both. */
function beside(x: number, w: number, y: number, h: number): { left: number; top: number } {
  const right = x + 10;
  return {
    left: right + TIP.w <= w ? right : Math.max(0, x - 10 - TIP.w),
    top: Math.min(y + 14, h - TIP.h),
  };
}

/** What the chart shows, in a sentence, for whoever does not see it. */
function inWords(rows: Row[]): string {
  const known = rows.filter((r) => r.smaAlt !== null);
  if (known.length === 0) return "No mean altitude is on record.";
  const about = (v: number) => `${fmtInt(Math.round(v))} km`;
  const heights = known.map((r) => r.smaAlt!);
  const [first, last] = [known[0], known[known.length - 1]];
  if (known.length === 1) return `Mean altitude on ${fullDate(first.day)}: ${about(first.smaAlt!)}.`;
  return (
    `Mean altitude from ${fullDate(first.day)} to ${fullDate(last.day)}: ${about(first.smaAlt!)} at first, ` +
    `${about(last.smaAlt!)} at last, at the lowest ${about(Math.min(...heights))} and at the highest ` +
    `${about(Math.max(...heights))}.`
  );
}

/** LifeTrack: one satellite's daily orbit history. The semi-major axis (signal line) rides inside a
    faint perigee..apogee band; a plateau then a clean break into decay is the "physics knows before
    the catalog" story made visible. Altitude framing (sma minus Earth radius) puts the line and the
    band on one scale. A day without an element set takes its room on the axis like any other. */
export function LifeTrack({
  data,
  variant = "full",
}: {
  data: LifeTrackData;
  variant?: "compact" | "full";
}) {
  const [ref, W] = useWidth<HTMLDivElement>();
  const H = variant === "compact" ? LIFETRACK_COMPACT_H : FULL_H;
  const rows = useMemo(
    () =>
      data.points.map<Row>((p) => ({
        day: p.day,
        smaAlt: p.sma_km !== null ? p.sma_km - EARTH_RADIUS_KM : null,
        sma: p.sma_km,
        perigee: p.perigee_km,
        apogee: p.apogee_km,
        elsets: p.elsets,
      })),
    [data.points],
  );
  // everything but the pointer's place, which moves often
  const drawn = useMemo(() => {
    if (rows.length === 0 || W === 0) return null;
    const heights = rows.flatMap((r) => [r.smaAlt, r.perigee, r.apogee]).filter((v) => v !== null);
    const ticks = heights.length > 0 ? altitudeTicks(Math.min(...heights), Math.max(...heights)) : [0, 1];
    const [lo, hi] = [ticks[0], ticks[ticks.length - 1]];
    const [first, last] = [rows[0].day, rows[rows.length - 1].day];
    const left = Math.max(EDGE.left, 8 + CHAR_W * Math.max(...ticks.map((km) => fmtInt(km).length)));
    const [wide, high] = [W - left - EDGE.right, H - EDGE.top - EDGE.bottom];
    const span = daysBetween(first, last);
    const x = (day: string) => left + wide * (span === 0 ? 0.5 : daysBetween(first, day) / span);
    const y = (km: number) => EDGE.top + high * (1 - (km - lo) / (hi - lo));
    const path = (points: [string, number][]) =>
      points.map(([day, km], i) => `${i ? "L" : "M"}${x(day).toFixed(1)},${y(km).toFixed(1)}`).join("");
    const edge = (key: "smaAlt" | "perigee" | "apogee") =>
      rows.flatMap<[string, number]>((r) => (r[key] === null ? [] : [[r.day, r[key]]]));
    const band = [...edge("apogee"), ...edge("perigee").reverse()];
    const days = dayTicks(first, last, Math.floor(wide / (variant === "compact" ? 80 : 96)) + 1);
    return {
      left,
      ticks,
      days,
      x,
      y,
      band: band.length > 2 ? `${path(band)}Z` : "",
      line: path(edge("smaAlt")),
      words: inWords(rows),
    };
  }, [rows, W, H, variant]);

  // the day under the pointer, and how far down the pointer is
  const [read, setRead] = useState<{ row: Row; top: number } | null>(null);
  const at = read && rows.includes(read.row) ? read : null; // not one of the satellite before
  // a finger leaves the day it chose on the screen, until it touches something else
  const reading = at !== null;
  useEffect(() => {
    if (!reading) return;
    const away = (e: PointerEvent) => {
      if (!ref.current?.contains(e.target as Node)) setRead(null);
    };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [reading, ref]);

  if (rows.length === 0) {
    return (
      <EmptyState
        title="no element-set history"
        message="No daily orbit series on record for this object."
      />
    );
  }

  const readAt = (e: MouseEvent) => {
    if (!drawn) return;
    const box = e.currentTarget.getBoundingClientRect();
    const off = (r: Row) => Math.abs(drawn.x(r.day) - (e.clientX - box.left));
    setRead({ row: rows.reduce((best, r) => (off(r) < off(best) ? r : best)), top: e.clientY - box.top });
  };

  return (
    <div className="lifetrack">
      <div
        ref={ref}
        className="lifetrack__plot"
        style={{ height: H }}
        onPointerMove={readAt}
        onClick={readAt}
        onPointerLeave={(e) => {
          if (e.pointerType === "mouse") setRead(null);
        }}
        onPointerCancel={() => setRead(null)}
      >
        {drawn ? (
          <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={drawn.words}>
            {drawn.ticks.map((km, i) => (
              <g key={km}>
                <line
                  x1={drawn.left}
                  x2={W - EDGE.right}
                  y1={drawn.y(km)}
                  y2={drawn.y(km)}
                  className={i === 0 ? "lifetrack__axis" : "lifetrack__grid"}
                />
                <text x={drawn.left - 8} y={drawn.y(km) + 3.5} textAnchor="end">
                  {fmtInt(km)}
                </text>
              </g>
            ))}
            {drawn.days.map(({ day, label }) => (
              // the last one stays inside the picture
              <text
                key={day}
                x={Math.min(drawn.x(day), W - (label.length * CHAR_W) / 2)}
                y={H - EDGE.bottom + 16}
                textAnchor="middle"
              >
                {label}
              </text>
            ))}
            <path d={drawn.band} className="lifetrack__band" />
            <path d={drawn.line} className="lifetrack__line" />
            {/* a line needs two days: the only one there is gets a dot, or the chart is empty */}
            {rows.length === 1 && rows[0].smaAlt !== null ? (
              <circle cx={drawn.x(rows[0].day)} cy={drawn.y(rows[0].smaAlt)} r={3} className="lifetrack__dot" />
            ) : null}
            {at ? (
              <g>
                <line
                  x1={drawn.x(at.row.day)}
                  x2={drawn.x(at.row.day)}
                  y1={EDGE.top}
                  y2={H - EDGE.bottom}
                  className="lifetrack__cursor"
                />
                {at.row.smaAlt === null ? null : (
                  <circle cx={drawn.x(at.row.day)} cy={drawn.y(at.row.smaAlt)} r={4} className="lifetrack__dot" />
                )}
              </g>
            ) : null}
          </svg>
        ) : null}
        {drawn && at ? (
          <div
            className="hm-tip"
            style={{ position: "absolute", whiteSpace: "nowrap", ...beside(drawn.x(at.row.day), W, at.top, H) }}
          >
            <div className="lifetrack__tipday num">{at.row.day}</div>
            <TipRow k="mean altitude" v={km(at.row.smaAlt)} />
            <TipRow k="perigee" v={km(at.row.perigee)} />
            <TipRow k="apogee" v={km(at.row.apogee)} />
            <TipRow k="semi-major axis" v={km(at.row.sma)} />
            <TipRow k="element sets" v={String(at.row.elsets)} />
          </div>
        ) : null}
      </div>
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

const km = (v: number | null) => (v === null ? DASH : `${fmtNum(v, 1)} km`);

function TipRow({ k, v }: { k: string; v: string }) {
  return (
    <div>
      <span className="hm-tip__k">{k} </span>
      <span className="hm-tip__v">{v}</span>
    </div>
  );
}

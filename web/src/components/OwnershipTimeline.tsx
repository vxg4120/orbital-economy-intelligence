import { useMemo } from "react";
import type { OwnershipSegment } from "../api/types";
import { fmtDate, fmtRangeEnd, fmtYear } from "../lib/format";
import { operatorName } from "../lib/stories";
import { EmptyState } from "./States";

const DAY = 86_400_000;

function toMs(iso: string | null, fallback: number): number {
  if (!iso) return fallback;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? fallback : t;
}

/** Horizontal ownership bar: one track for the owners, one after the other, and one for each
    partner of a joint satellite, because partners hold it at the same time. Each segment is
    labeled with operator + valid range; the boundary between consecutive owner segments (an
    acquisition) is marked with a dashed rule and its date. This is the OneWeb→Eutelsat problem
    made visible.

    The graph leaves the last owner's range open. With `gone` the bar ends on the day the satellite
    left orbit, or the page would say that NASA owns a satellite "to the present" that came down in
    1988. */
export function OwnershipTimeline({
  segments,
  gone = null,
}: {
  segments: OwnershipSegment[];
  /** for a satellite that is out of orbit: the day it left, and that day as its card says it */
  gone?: { date: string | null; said: string } | null;
}) {
  const now = Date.now();
  const last = gone?.date ?? null;
  const endOf = (s: OwnershipSegment) => s.valid_to ?? last;

  const model = useMemo(() => {
    if (segments.length === 0) return null;
    const starts = segments.map((s) => toMs(s.valid_from, now));
    const ends = segments.map((s) => toMs(s.valid_to ?? last, now));
    const min = Math.min(...starts);
    // pad the open (present) end by ~4% so a current segment always has width.
    const max = Math.max(...ends, ...starts, min + DAY);
    const span = Math.max(max - min, DAY);
    const padded = max + span * 0.02;
    const domain = Math.max(padded - min, DAY);

    const trackOf = (s: OwnershipSegment) => (s.role === "owner" ? s.role : `${s.role} ${s.operator_id}`);
    const keys = Array.from(new Set(segments.map(trackOf)));
    const tracks = keys.map((key) => ({
      key,
      role: key.split(" ")[0],
      segs: segments
        .filter((s) => trackOf(s) === key)
        .sort((a, b) => toMs(a.valid_from, min) - toMs(b.valid_from, min))
        .map((s) => {
          const from = toMs(s.valid_from, min);
          const to = toMs(s.valid_to ?? last, padded);
          return {
            seg: s,
            left: ((from - min) / domain) * 100,
            width: Math.max(((to - from) / domain) * 100, 1.5),
            current: s.valid_to === null && gone === null,
          };
        }),
    }));

    // internal boundaries (transfers) on the owner role only: a partner is no change of custody
    // and must not draw a transfer mark
    const boundaries = tracks
      .filter((r) => r.role === "owner")
      .flatMap((r) =>
        r.segs
          .filter((_, i) => i > 0)
          .map((s) => ({ left: s.left, date: s.seg.valid_from })),
      );
    const open = segments.some((s) => s.valid_to === null);

    return { min, max, domain, padded, tracks, boundaries, open };
  }, [segments, now, last, gone === null]);

  if (!model) {
    return <EmptyState title="No ownership on record" message="No resolved operator segments for this object." />;
  }

  const startYear = new Date(model.min).getUTCFullYear();
  // the padding is geometry (a current segment always has width); the label is the record
  const endYear = new Date(model.max).getUTCFullYear();
  const until = (s: OwnershipSegment) => (s.valid_to === null && gone ? gone.said : fmtRangeEnd(s.valid_to));
  const axisEnd = !model.open ? endYear : gone === null ? "present" : last === null ? gone.said : endYear;

  return (
    <div className="timeline">
      {model.tracks.map((r) => (
        <div
          className={`tl-row${r.role === "owner" && model.boundaries.length > 0 ? " tl-row--tagged" : ""}`}
          key={r.key}
        >
          <span className="tl-role">{r.role}</span>
          <div className="tl-track">
            {r.segs.map((s, i) => (
              <div
                key={`${s.seg.operator_id}-${i}`}
                className={`tl-seg${s.current ? " is-current" : ""}`}
                style={{ left: `${s.left}%`, width: `${s.width}%` }}
                title={`${operatorName(s.seg.operator_name)} · ${fmtDate(s.seg.valid_from)} → ${until(
                  s.seg,
                )} · source ${s.seg.source}`}
              >
                <span className="tl-seg__op">{operatorName(s.seg.operator_name)}</span>
                {/* a segment too narrow for two full dates shows their years instead (theme.css
                    picks the form from the label's own width); the full dates stay in the
                    title and in the status table */}
                <span className="tl-seg__range num">
                  <span className="tl-seg__range-full">
                    {fmtDate(s.seg.valid_from)} → {until(s.seg)}
                  </span>
                  <span className="tl-seg__range-short">
                    {/* an open range has a shorter form still: "2023 → present" lost its end */}
                    {endOf(s.seg)
                      ? `${fmtYear(s.seg.valid_from)} → ${fmtYear(endOf(s.seg))}`
                      : `${gone ? "from" : "since"} ${fmtYear(s.seg.valid_from)}`}
                  </span>
                </span>
              </div>
            ))}
            {r.role === "owner" &&
              model.boundaries.map((b, i) => (
                // past the midpoint the tag hangs left of its rule (theme.css), so it never
                // runs out past the track's right edge on a phone
                <div
                  className={`tl-boundary${b.left > 50 ? " tl-boundary--late" : ""}`}
                  key={i}
                  style={{ left: `${b.left}%` }}
                >
                  <span className="tl-boundary__tag">⤳ transfer {fmtDate(b.date)}</span>
                </div>
              ))}
          </div>
        </div>
      ))}
      <div className="tl-axis">
        <span />
        <div className="tl-axis__scale">
          <span className="num">{startYear}</span>
          <span className="num">{axisEnd}</span>
        </div>
      </div>
    </div>
  );
}

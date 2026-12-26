import { fmtInt } from "../lib/format";

export interface BarDatum {
  key: string;
  label: string;
  value: number;
}

/** A few numbers that make up a whole, as bars: each has its number at the end and its share of the
    whole beside it. The longest bar takes the room there is. */
export function MiniBar({ name, data, fills }: { name: string; data: BarDatum[]; fills: Record<string, string> }) {
  const total = data.reduce((sum, d) => sum + d.value, 0);
  const longest = Math.max(1, ...data.map((d) => d.value));
  // to a screen reader the chart is one picture, and its name reads the numbers out
  const numbers = data.map((d) => `${d.label} ${fmtInt(d.value)}`).join(", ");
  return (
    <div className="minibar-wrap" role="img" aria-label={`${name}: ${numbers}.`}>
      {data.map((d) => (
        <div key={d.key} className="minibar">
          <span className="minibar__k">{d.label}</span>
          <span className="minibar__track">
            <span
              className="minibar__bar"
              style={{
                width: `${((d.value / longest) * 100).toFixed(2)}%`,
                background: fills[d.key] ?? "var(--st-unknown)",
              }}
            />
            <span className="minibar__val">{fmtInt(d.value)}</span>
          </span>
          <span className="minibar__share">
            {total > 0 ? `${((d.value / total) * 100).toFixed(1)}%` : null}
          </span>
        </div>
      ))}
    </div>
  );
}

import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { EnvironmentStrip, labelledStorms } from "../components/EnvironmentStrip";
import type { EnvironmentResponse, EnvironmentRow } from "../api/types";

// the chart's box on a phone; a static render measures nothing
vi.mock("../hooks/useWidth", () => ({ useWidth: () => [{ current: null }, 326] as const }));

const env = (kp_max: number | null, storm_level: string | null = null): EnvironmentResponse => ({
  rows: [],
  latest_observed: {
    day: "2026-10-01",
    kp_max,
    ap_avg: 27,
    ap_max: 39,
    storm_level,
    f107_obs: null,
    f107_obs_center81: null,
  },
  worst_drag_day: null,
  note: "",
  attribution: "",
});

/** The geomagnetic tile names NOAA's band for the day's peak Kp: a Kp 4.3 day read "quiet"
    before, because only a storm level had a word. */
describe("EnvironmentStrip Kp band", () => {
  const sub = (e: EnvironmentResponse) => {
    const html = renderToStaticMarkup(<EnvironmentStrip env={e} />);
    return /Ap 27 · 2026-10-01|Ap peak 39 · 2026-10-01/.exec(html) ? html : html;
  };
  it("bands quiet, unsettled, active and storm at 3, 4 and 5", () => {
    expect(sub(env(2.7))).toContain("quiet · Ap 27 · 2026-10-01");
    expect(sub(env(3))).toContain("unsettled · Ap 27 · 2026-10-01");
    expect(sub(env(4.3))).toContain("active · Ap 27 · 2026-10-01");
    expect(sub(env(5))).toContain("storm · Ap 27 · 2026-10-01");
  });
  it("keeps the storm-level wording when NOAA assigned one", () => {
    expect(sub(env(5.7, "G1"))).toContain("G1 storm · Ap peak 39 · 2026-10-01");
  });
  it("starts with the Ap when the day has no Kp (no dangling separator)", () => {
    const html = sub(env(null));
    expect(html).toContain(">Ap 27 · 2026-10-01<");
    expect(html).not.toContain("· Ap 27 · 2026-10-01");
  });
});

/** Audit 2026-12-22: the API sends the coming week from CelesTrak's forecast, and the strip drew
    those days like past days without a measurement ("2026-12-25: no fleet median"), and a storm
    in the forecast like one that had happened. */
describe("EnvironmentStrip forecast days", () => {
  const day = (over: Partial<EnvironmentRow>): EnvironmentRow => ({
    day: "2026-12-20",
    kp_max: 2,
    ap_avg: 5,
    ap_max: 9,
    f107_obs: 120,
    f107_obs_center81: 125,
    f107_data_type: "OBS",
    storm_level: null,
    sats_observed: 14000,
    median_dsma_m: -6,
    p10_dsma_m: -90,
    p90_dsma_m: 40,
    ...over,
  });
  const withheld = { median_dsma_m: null, sats_observed: null, p10_dsma_m: null, p90_dsma_m: null };
  const ahead = (over: Partial<EnvironmentRow>) => day({ f107_data_type: "PRD", ...withheld, ...over });
  const strip = (...rows: EnvironmentRow[]) =>
    renderToStaticMarkup(<EnvironmentStrip env={{ ...env(2), rows }} />);
  const measured = day({});
  const gap = day({ day: "2026-12-21", ...withheld });
  const name = (html: string) => /role="img" aria-label="([^"]*)"/.exec(html)![1];
  /** The mark and the label of one day. */
  const mark = (html: string, iso: string) =>
    html.split("<g").find((g) => g.includes(`<title>${iso}`))!.split("</g>")[0];

  it("says forecast and the expected Kp, and keeps the past day without a median apart", () => {
    const html = strip(measured, gap, ahead({ day: "2026-12-22", kp_max: 3.5 }), ahead({ day: "2026-12-23", kp_max: null }));
    expect(html).toContain("<title>2026-12-21: no fleet median</title>");
    expect(html).toContain("<title>2026-12-22: forecast, Kp 3.5</title>");
    expect(html).toContain("<title>2026-12-23: forecast</title>");
    // the same shape at another day must not be the same drawing
    const shape = (iso: string) => mark(html, iso).replace(/x="[^"]*"|<title>.*?<\/title>/g, "");
    expect(shape("2026-12-22")).toBe(shape("2026-12-23"));
    expect(shape("2026-12-22")).not.toBe(shape("2026-12-21"));
  });

  it("says forecast in the name a screen reader gets, and beside the bars", () => {
    const html = strip(measured, ahead({ day: "2026-12-21" }), ahead({ day: "2026-12-22" }));
    expect(name(html)).toContain("2 days are a forecast");
    expect(name(strip(measured, ahead({ day: "2026-12-21" })))).toContain("1 day is a forecast");
    expect(html).toContain("forecast, nothing measured yet");
  });

  it("says nothing of a forecast when every day has been observed", () => {
    const html = strip(measured, gap);
    expect(html).not.toContain("forecast");
  });

  it("does not draw a storm in the forecast like one that happened", () => {
    const stormy = { storm_level: "G1", kp_max: 5.3 };
    const html = strip(
      day({ ...stormy, day: "2026-12-19" }),
      day({ ...stormy, ...withheld, day: "2026-12-20" }),
      ahead({ ...stormy, day: "2026-12-22" }),
      // CelesTrak's monthly predictions carry their own letters
      ahead({ ...stormy, day: "2026-12-23", f107_data_type: "PRM" }),
    );
    expect(html).toContain("<title>2026-12-22: forecast, G1 storm, Kp 5.3</title>");
    expect(html).toContain("<title>2026-12-23: forecast, G1 storm, Kp 5.3</title>");
    const label = (iso: string) => /<text[^>]*>G1<\/text>/.exec(mark(html, iso))![0].replace(/x="[^"]*"/, "");
    expect(label("2026-12-19")).toBe(label("2026-12-20"));
    expect(label("2026-12-22")).toBe(label("2026-12-23"));
    expect(label("2026-12-22")).not.toBe(label("2026-12-20"));
    // the storm colour is for storms that were measured
    expect(mark(html, "2026-12-20")).toContain('fill="var(--signal)"');
    expect(mark(html, "2026-12-22")).not.toContain('fill="var(--signal)"');
  });

  /* The element sets and the indices are pulled apart, so a night on which only the indices fail
     leaves a day with a measured fall and a forecast Kp. */
  it("keeps a measured fall measured on a day whose Kp is still a forecast", () => {
    const today = day({ day: "2026-12-22", f107_data_type: "PRD", storm_level: "G1", kp_max: 5.3, median_dsma_m: -31 });
    const rows = [measured, today, ahead({ day: "2026-12-23" })];
    const worst = { day: today.day, storm_level: "G1", kp_max: 5.3, ap_avg: 40, sats_observed: 14000, median_dsma_m: -31 };
    const html = renderToStaticMarkup(<EnvironmentStrip env={{ ...env(2), rows, worst_drag_day: worst }} />);
    expect(html).toContain("<title>2026-12-22: -31 m/day (forecast: G1 storm, Kp 5.3)</title>");
    const bar = (iso: string) => /<rect[^>]*>/.exec(mark(html, iso))![0].replace(/ (x|y|height)="[^"]*"/g, "");
    expect(bar("2026-12-22")).toBe(bar("2026-12-20"));
    expect(name(html)).toContain("1 day is a forecast");
    // the tile beside it names the day and the fall, and no storm
    expect(html).toContain("-31 m/day</div>");
    expect(html).toContain("2026-12-22 · median of 14,000 sats");
    const observed = { ...env(2), rows: [measured, { ...today, f107_data_type: "OBS" }], worst_drag_day: worst };
    expect(renderToStaticMarkup(<EnvironmentStrip env={observed} />)).toContain("2026-12-22 · G1 storm · median of");
  });
});

/** The strip was drawn 640 wide and scaled to its box: its 8px storm labels came out at four pixels
    on a phone, and those of two days in a row were printed over each other. */
describe("EnvironmentStrip on a narrow screen", () => {
  const row = (n: number, storm_level: string | null, kp_max: number) =>
    ({ day: `2026-11-${String(n).padStart(2, "0")}`, storm_level, kp_max, median_dsma_m: -5 }) as EnvironmentRow;

  it("is drawn in the pixels of its box, with labels of ten pixels", () => {
    const html = renderToStaticMarkup(
      <EnvironmentStrip env={{ ...env(2), rows: [row(1, null, 2), row(2, "G1", 5)] }} />,
    );
    expect(html).toContain('viewBox="0 0 326 98" width="326"');
    expect(html).toMatch(/<text[^>]*font-size="10"[^>]*>G1</);
  });

  it("labels the stronger of two storms that are too close for two labels", () => {
    const days = [row(1, "G1", 5), row(2, "G3", 7), row(3, "G2", 6), ...[4, 5, 6].map((n) => row(n, null, 2)), row(7, "G1", 5.3)];
    expect([...labelledStorms(days, 4)]).toEqual(["2026-11-02", "2026-11-07"]);
    expect([...labelledStorms(days, 20)]).toHaveLength(4);
  });
});

it("does not call the largest fall a drag day, which the note under the bars denies", () => {
  const worst = { day: "2026-11-11", storm_level: null, kp_max: 2.7, ap_avg: 6, sats_observed: 15540, median_dsma_m: -17.8 };
  const html = renderToStaticMarkup(<EnvironmentStrip env={{ ...env(2), worst_drag_day: worst }} />);
  expect(html).toContain("Largest one-day fall shown");
  expect(html).not.toMatch(/drag/i);
});

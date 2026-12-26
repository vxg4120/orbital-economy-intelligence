import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";
import type { ReactElement } from "react";
import { StarlinkBody, StarlinkChart, starlinkAnswer, starlinkFaq } from "../views/Starlink";
import { ConstellationRace } from "../components/Stories";
import type { StarlinkResponse, StoriesResponse } from "../api/types";
import starlinkFixture from "../api/fixtures/starlink.json";
import storiesFixture from "../api/fixtures/stories.json";
import faqFixture from "../api/fixtures/starlink_faq.json";

// useWidth measures the chart's box in a layout effect, which never runs in a static render, so
// the chart would draw nothing. A fixed width lets these tests see the SVG.
const CHART_W = 600;
vi.mock("../hooks/useWidth", () => ({
  useWidth: () => [{ current: null }, CHART_W] as const,
}));

const base = starlinkFixture as StarlinkResponse;
const html = (el: ReactElement) =>
  renderToStaticMarkup(<StaticRouter location="/starlink">{el}</StaticRouter>);
const text = (h: string) => h.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");

describe("Starlink fixture", () => {
  it("is internally consistent, so the page's numbers agree with each other", () => {
    const last = base.monthly[base.monthly.length - 1];
    expect(last.partial).toBe(true);
    expect(last.in_orbit).toBe(base.in_orbit);
    expect(base.launched_total - base.reentered_total).toBe(base.in_orbit);
    expect(base.monthly.reduce((n, m) => n + m.launched, 0)).toBe(base.launched_total);
  });
});

describe("StarlinkBody", () => {
  it("answers the question with the count and the as-of date", () => {
    expect(starlinkAnswer(base)).toBe(
      "6,865 Starlink satellites were in orbit on October 16, 2026, counted from the public satellite catalogs.",
    );
    const t = text(html(<StarlinkBody s={base} />));
    expect(t).toContain(starlinkAnswer(base));
  });

  it("renders the six tiles from the payload", () => {
    const t = text(html(<StarlinkBody s={base} />));
    for (const label of [
      "In orbit",
      "Operational",
      "Launched",
      "Reentered",
      "Launched in 2026",
      "Reentered, last 30 days",
    ]) {
      expect(t).toContain(label);
    }
    expect(t).toContain("6,865");
    expect(t).toContain("6,465");
    expect(t).toContain("10,260");
    expect(t).toContain("Status as the catalogs report it.");
    expect(t).toContain("965 in 2026 so far");
  });

  it("gives every count in full, so that two close ones are told apart", () => {
    // The live counts of December 2026: both were shown as 11.1K, side by side.
    const s: StarlinkResponse = { ...base, in_orbit: 11145, operational: 11086 };
    const values = [...html(<StarlinkBody s={s} />).matchAll(/stat__value[^>]*>([^<]*)</g)].map((m) => m[1]);
    expect(values).toEqual(["11,145", "11,086", "10,260", "3,395", "1,740", "92"]);
  });

  it("says status is unavailable when operational is null, with no invented figure", () => {
    const s: StarlinkResponse = { ...base, operational: null };
    const t = text(html(<StarlinkBody s={s} />));
    expect(t).toContain("n/a");
    expect(t).toContain("Status data is unavailable for this count.");
    expect(t).not.toContain("6,465");
    expect(starlinkFaq(s)[0].a).not.toContain("active");
  });

  it("handles an empty monthly series", () => {
    const s: StarlinkResponse = {
      ...base,
      in_orbit: 0,
      operational: 0,
      launched_total: 0,
      reentered_total: 0,
      launched_ytd: 0,
      reentered_ytd: 0,
      reentered_30d: 0,
      first_launch: null,
      monthly: [],
      recent_launches: [],
      recent_reentries: [],
    };
    const t = text(html(<StarlinkBody s={s} />));
    expect(t).toContain("No monthly series yet");
    expect(t).toContain("No launches on record");
    expect(t).toContain("No reentries on record");
    expect(t).toContain("0 Starlink satellites were in orbit on October 16, 2026");
  });

  it("marks the partial month in the screen-reader table and the note", () => {
    const t = text(html(<StarlinkBody s={base} />));
    expect(t).toContain("October 2026 (so far)");
    expect(t).toContain("October 2026 is partial: it runs through October 16");
  });

  it("dates a reentry no more exactly than a catalog does, and counts no days to such a date", () => {
    const [r] = base.recent_reentries;
    const row = (decay_precision: "day" | "month") => {
      const s = { ...base, recent_reentries: [{ ...r, date: "2026-10-01", decay_precision }] };
      return text(html(<StarlinkBody s={s} />).split("</tr>").find((tr) => tr.includes(r.name))!);
    };
    expect(row("day")).toMatch(/2026-10-01.*(years|days?)/);
    expect(row("month")).toContain("October 2026");
    expect(row("month")).not.toMatch(/2026-10-01|years|days?/);
  });

  it("links every launch lead and every reentry to the resolver", () => {
    const out = html(<StarlinkBody s={base} />);
    for (const l of base.recent_launches) expect(out).toContain(`href="/resolver/${l.lead_satellite_id}"`);
    for (const r of base.recent_reentries) expect(out).toContain(`href="/resolver/${r.satellite_id}"`);
    expect(out).toContain('href="/"');
  });

  it("writes the FAQ the server puts in the FAQPage JSON-LD, word for word", () => {
    // api/starlink_head.py faq() must produce this same list (tests/test_starlink_head.py), so
    // the structured data never names a question this page does not show.
    expect(starlinkFaq(base)).toEqual(faqFixture.with_status);
    expect(starlinkFaq({ ...base, operational: null })).toEqual(faqFixture.without_status);
    const t = text(html(<StarlinkBody s={base} />)).replace(/&quot;/g, '"');
    for (const f of faqFixture.with_status) {
      expect(t).toContain(f.q);
      expect(t).toContain(f.a);
    }
  });

  it("asks about catalog status, not whether satellites work, and never says a launch carried", () => {
    const all = starlinkFaq(base)
      .map((f) => `${f.q} ${f.a}`)
      .join(" ");
    expect(all).not.toMatch(/working|carried/i);
    expect(all).toContain("a catalog status, not a SpaceX figure");
  });

  it("says a new satellite counts once a catalog names it", () => {
    const t = text(html(<StarlinkBody s={base} />));
    expect(t).not.toContain("follows every launch");
    expect(t).toContain("once a catalog lists it under a Starlink name");
  });

  it("renders FAQ questions and answers as direct children of the list", () => {
    const out = html(<StarlinkBody s={base} />);
    const faq = out.slice(out.indexOf('<div class="faq">'));
    expect(faq.startsWith('<div class="faq"><h3 class="faq__q">')).toBe(true);
    expect(faq).toContain('</p><h3 class="faq__q">');
  });

  it("writes the FAQ from the live numbers, with no dashes in the copy", () => {
    const all = starlinkFaq(base)
      .map((f) => f.a)
      .join(" ");
    expect(all).toContain("6,865 as of Oct 16, 2026");
    expect(all).toContain("Of those, 6,465 have an active latest status");
    expect(all).toContain("10,260 from the first launch on May 24, 2019 through Oct 16, 2026, 1,740 of them in 2026.");
    expect(all).toContain("3,395 had reentered the atmosphere by Oct 16, 2026: 965 in 2026 and 92 in the 30 days to Oct 16, 2026.");
    expect(all).not.toMatch(/[–—]/);
    expect(starlinkAnswer(base)).not.toMatch(/[–—]/);
    const noFirst = starlinkFaq({ ...base, first_launch: null })[1].a;
    expect(noFirst).toBe("10,260 through Oct 16, 2026, 1,740 of them in 2026.");
  });
});

describe("StarlinkChart", () => {
  const chart = (s: StarlinkResponse) => html(<StarlinkChart s={s} />);
  const fills = (out: string) => [...out.matchAll(/<path d="[^"]*" fill="([^"]*)"/g)].map((m) => m[1]);
  const circle = (out: string) => out.match(/<circle [^>]*>/)?.[0] ?? "";

  it("hatches only the partial month's launch column, dims its reentry column and hollows its point", () => {
    const out = chart(base);
    expect(out).toContain(`<svg width="${CHART_W}"`);
    const hatched = fills(out).filter((f) => f.startsWith("url(#"));
    expect(hatched).toHaveLength(1);
    expect(out).toContain(`<pattern id="${hatched[0].slice(5, -1)}"`);
    expect(out.match(/opacity="0.55"/g)).toHaveLength(1);
    expect(circle(out)).toContain('fill="var(--surface)"');
    expect(circle(out)).toContain('stroke="var(--signal)"');
    expect(out).toContain(
      "Starlink satellites in orbit at each month end, May 2019 to October 2026: 6,865 at the latest point, " +
        "the most in October 2026 with 6,865. October 2026 runs through October 16.",
    );
  });

  it("draws every month solid with a filled last point when no month is partial", () => {
    const s: StarlinkResponse = { ...base, monthly: base.monthly.map((m) => ({ ...m, partial: false })) };
    const out = chart(s);
    expect(fills(out).some((f) => f.startsWith("url(#"))).toBe(false);
    expect(out).not.toContain('opacity="0.55"');
    expect(circle(out)).toContain('fill="var(--signal)"');
    expect(out).not.toContain("runs through");
  });

  it("keeps the in-orbit line inside the plot, from the first month to the last", () => {
    const out = chart(base);
    const d = out.match(/<path d="([^"]*)" fill="none" stroke="var\(--signal\)"/)?.[1] ?? "";
    const pts = [...d.matchAll(/[ML]([\d.]+),([\d.]+)/g)].map((m) => [Number(m[1]), Number(m[2])]);
    expect(pts).toHaveLength(base.monthly.length);
    for (const [x, y] of pts) {
      expect(x).toBeGreaterThanOrEqual(40);
      expect(x).toBeLessThanOrEqual(CHART_W - 8);
      expect(y).toBeGreaterThanOrEqual(16);
      expect(y).toBeLessThanOrEqual(192);
    }
    // x increases month by month, and the last point sits at the latest count
    expect(pts.every((p, i) => i === 0 || p[0] > pts[i - 1][0])).toBe(true);
    const yearLabels = [...out.matchAll(/class="story-chart__year">(\d{4})</g)].map((m) => m[1]);
    expect(yearLabels[0]).toBe("2019");
    expect(yearLabels).toContain("2026");
  });

  it("names the year of the first month only with room before the next: they ran into each other", () => {
    const years = (from: string) => {
      const monthly = base.monthly.filter((m) => m.month >= from);
      return [...chart({ ...base, monthly }).matchAll(/class="story-chart__year">(\d{4})</g)].map((m) => m[1]).slice(0, 2);
    };
    expect(years("2020-02")).toEqual(["2020", "2021"]);
    expect(years("2019-11")).toEqual(["2020", "2021"]);
    expect(years("2020-01")).toEqual(["2020", "2021"]);
  });
});

describe("ConstellationRace", () => {
  // The link stood in Starlink's card, where its three lines pushed the chart above the other four.
  it("links to the Starlink hub below the cards", () => {
    const out = renderToStaticMarkup(
      <StaticRouter location="/">
        <ConstellationRace s={storiesFixture as unknown as StoriesResponse} />
      </StaticRouter>,
    );
    const below = out.indexOf('class="hint story__hint"');
    expect(out.indexOf('href="/starlink"')).toBeGreaterThan(below);
    expect(out.slice(out.indexOf('class="race"'), below)).not.toContain("<a ");
  });
});

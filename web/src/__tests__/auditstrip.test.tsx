import { afterEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { AuditSummary } from "../api/types";
import auditFixture from "../api/fixtures/audit_summary.json";
import { AuditStrip } from "../components/AuditStrip";

const summary = auditFixture as unknown as AuditSummary;
const render = (s: AuditSummary) => renderToStaticMarkup(<AuditStrip summary={s} />);
const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'");

/** The Kuiper card states the FCC obligation of DA 26-553 (1,616 by 2026-07-30), judges it on
    what was in orbit on that date, and says what the order did and did not do about the miss. */
describe("Kuiper milestone", () => {
  it("measures the July 2026 obligation against the satellites in orbit on the deadline", () => {
    const t = text(render(summary));
    expect(t).toContain("/ 1,616 required");
    expect(t).toContain("missed by 1,224");
    expect(t).toContain("(392 in orbit on that date)");
    expect(t).not.toContain("1,618");
  });
  // The card used to say "deadline 2026-07-30 passed 145d ago" and "at 59/30d, 1,616 reached ~2028-07-30".
  describe("in words", () => {
    afterEach(() => vi.useRealTimers());
    const at = (now: string, over: Partial<AuditSummary["kuiper_milestone"]>) => {
      vi.useFakeTimers({ now: new Date(`${now}T12:00:00Z`) });
      const t = text(render({ ...summary, kuiper_milestone: { ...summary.kuiper_milestone, ...over } }));
      return t.slice(t.indexOf("/ 1,616 required") + 16, t.indexOf("Lingering LEO payloads"));
    };
    it("says when the count would be reached at the pace of the last month", () => {
      const t = at("2026-12-22", { deployed_total: 459, deployed_last_30d: 59 });
      expect(t).toMatch(/^▲ missed 145 days ago/);
      expect(t).toContain("The deadline of July 30, 2026 was missed by 1,224 (392 in orbit on that date).");
      expect(t).toContain(
        "With 59 launched in the last 30 days, the required count would be reached around Aug 2028.",
      );
    });
    it("claims no date when nothing was launched, or when the count was reached late", () => {
      const none = at("2026-12-22", { deployed_last_30d: 0 });
      expect(none).toContain("None was launched in the last 30 days.");
      expect(none).not.toContain("would be reached");
      const late = at("2028-12-22", { deployed_total: 1700 });
      expect(late).toContain("The required count has been reached since.");
    });
    it("looks ahead while the deadline is still to come", () => {
      const t = at("2026-07-29", { deployed_total: 459, deployed_last_30d: 59 });
      expect(t).toMatch(/^▲ 1 day left/);
      expect(t).toContain(
        "With 59 launched in the last 30 days, about 461 would be launched by July 30, 2026: short of target.",
      );
    });
  });
  it("cites the FCC order and says the deadline was not extended", () => {
    const html = render(summary);
    expect(html).toContain('href="https://docs.fcc.gov/public/attachments/DA-26-553A1.pdf"');
    const t = text(html);
    expect(t).toContain("The FCC did not extend this deadline");
    expect(t).toContain("order (DA 26-553) waived");
    expect(t).toContain("until July 30, 2029 to deploy all 3,232");
  });
  it("leaves the order out when the obligation was met", () => {
    const met = {
      ...summary,
      kuiper_milestone: { ...summary.kuiper_milestone, deployed_by_deadline: 1700 },
    };
    const t = text(render(met));
    expect(t).toContain("obligation met with 1,700 in orbit on that date");
    expect(t).not.toContain("DA 26-553");
  });

  // Audit 2026-12-22: the live card said 459, and 388, 41 and 6 beside it.
  const parts = (html: string) =>
    [...html.matchAll(/class="kuiper__leg">.*?<\/span>([a-z ]+)<span[^>]*>([\d,]+)<\/span>/g)].map(
      ([, label, n]) => [label.trim(), Number(n.replace(",", ""))] as const,
    );
  const withParts = (over: Partial<AuditSummary["kuiper_milestone"]>) => ({
    ...summary,
    kuiper_milestone: { ...summary.kuiper_milestone, ...over },
  });
  it("lists parts that add up to the number deployed", () => {
    const shown = parts(render(summary));
    expect(shown.map(([label]) => label)).toEqual(["at shell", "raising", "deorbited", "other"]);
    expect(shown.reduce((sum, [, n]) => sum + n, 0)).toBe(summary.kuiper_milestone.deployed_total);
  });
  it("says what the other satellites are, and only when there are some", () => {
    const some = render(withParts({ other: 24 }));
    expect(parts(some)).toContainEqual(["other", 24]);
    expect(text(some)).toContain("At shell: within 15 km of 630 km. Other: above the shell, or no orbit on record yet.");
    // none left over, and an older API that does not send the field
    for (const other of [0, undefined]) {
      const none = render(withParts({ other }));
      expect(parts(none).map(([label]) => label)).toEqual(["at shell", "raising", "deorbited"]);
      expect(text(none)).not.toContain("Other:");
    }
  });
});

/** Audit 2026-12-22: the tile counted Starlinks that were lowered once and are held in place. It
    now asks for a real fall, and says which fall it asks for. */
describe("the decaying tile", () => {
  const tile = (html: string) => html.slice(html.indexOf('class="decay-tile"'));
  it("states the rule it counts by, in its text and in its title", () => {
    const html = tile(render(summary));
    const title = /title="([^"]+)"/.exec(html)![1];
    for (const said of [text("<div " + html), title]) {
      expect(said).toContain("at least 15 km below");
      expect(said).toContain("more than 0.25 km");
    }
    expect(html).not.toContain("post-plateau");
  });
});

/** The lingering panel counts only the eight fleets whose element history is loaded, and it says
    so, so that an absent operator is not read as one with no lingering payloads. */
describe("Lingering LEO payloads", () => {
  it("names the fleet universe it counts", () => {
    const t = text(render(summary));
    expect(t).toContain("eight fleets");
    expect(t).toContain(
      "Only the eight fleets whose Space-Track element history has been loaded since mid-2025 are counted",
    );
    expect(t).toContain("A fleet with no lingering payloads is not listed.");
  });
  it("says which universe is empty when no fleet has a lingering payload", () => {
    const t = text(render({ ...summary, lingering_leaderboard: [] }));
    expect(t).toContain("None of the eight fleets has an inactive payload loitering above 500 km.");
  });
});

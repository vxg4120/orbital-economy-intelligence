import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";
import { ComingDown, ReenteringSoon, soonLead } from "../components/Stories";
import type { StoriesResponse, UpcomingReentries } from "../api/types";
import fixture from "../api/fixtures/reentries_upcoming.json";
import stories from "../api/fixtures/stories.json";

const base = fixture as UpcomingReentries;
const html = (r: UpcomingReentries) =>
  renderToStaticMarkup(
    <StaticRouter location="/">
      <ReenteringSoon r={r} />
    </StaticRouter>,
  );

const empty: UpcomingReentries = {
  ...base,
  counts: { payload: 0, rocket_body: 0, debris: 0, unknown: 0, starlink: 0 },
  rows: [],
};

/** docs/specs/spacetrack-reentry-predictions.md: the panel says the dates are predictions, whose
    source is Space-Track, and how old the set is. */
describe("ReenteringSoon", () => {
  it("leads with the counts by type and the Starlink share", () => {
    expect(soonLead(base)).toBe(
      "Space-Track predicts that 8 objects will reenter by December 13: 4 payloads, " +
        "1 rocket body, 2 pieces of debris and 1 object of unknown type. 2 of the payloads " +
        "are Starlink satellites.",
    );
  });

  it("lists the payloads other than Starlink, linked to the resolver", () => {
    const out = html(base);
    expect(out).toContain("The payloads expected first, other than Starlink");
    expect(out).toContain('href="/resolver/30211"');
    expect(out).toContain("SAOCOM 1A");
    expect(out).toContain("CUBESAT XI");
    expect(out).not.toContain("STARLINK-1009");
    expect(out).not.toContain("CZ-2C R/B");
    expect(out).toContain("predicted");
  });

  it("falls back to every object other than Starlink, by date, and names unmatched ones", () => {
    const rows = base.rows.filter((x) => x.object_type !== "PAYLOAD" || x.name?.startsWith("STARLINK"));
    const out = html({ ...base, rows });
    expect(out).toContain("The objects expected first, other than Starlink");
    expect(out).not.toContain("STARLINK-1009");
    expect(out).toContain("not in the catalog graph yet");
    expect(out).not.toContain('href="/resolver/null"');
    // By predicted date across types: the unmatched object (Oct 18) leads the rocket body.
    expect(out.indexOf("OBJECT A")).toBeLessThan(out.indexOf("CZ-2C R/B"));
    expect(out.indexOf("CZ-2C R/B")).toBeLessThan(out.indexOf("FENGYUN 1C DEB"));
  });

  it("keeps Starlink debris in the fallback list, as the API counts it as debris", () => {
    const rows = [
      { ...base.rows[6], norad_id: 1, name: "STARLINK-1007 DEB", predicted_date: "2026-10-20" },
    ];
    const out = html({ ...base, rows, counts: { ...empty.counts, debris: 1 } });
    expect(out).toContain("STARLINK-1007 DEB");
    expect(soonLead({ ...base, rows, counts: { ...empty.counts, debris: 1 } })).not.toContain(
      "Starlink",
    );
  });

  it("lists nothing when every object is a Starlink", () => {
    const rows = base.rows.filter((x) => x.name?.startsWith("STARLINK"));
    const out = html({ ...base, rows, counts: { ...empty.counts, payload: 2, starlink: 2 } });
    expect(out).not.toContain("expected first");
    expect(out).toContain("All of the payloads are Starlink satellites.");
  });

  it("says the dates are predictions and when the set was issued", () => {
    const out = html(base);
    expect(out).toContain("These are predictions, not reentries. A date can be off by about a fifth of the time");
    expect(out).toContain("the newest prediction in this set was issued on October 14");
    expect(out).toContain("A prediction never changes a decay date on this site.");
  });

  it("is honest before the first pull and after an empty one", () => {
    expect(soonLead({ ...empty, as_of: null, pulled_at: null })).toBe(
      "Space-Track's weekly reentry predictions have not been pulled yet.",
    );
    expect(soonLead(empty)).toBe(
      "None of the objects in Space-Track's newest predictions is listed here for the next 60 days. " +
        "An object is left out when it has already come down, when its predicted date is outside that window, or when its date cannot be read.",
    );
    expect(html({ ...empty, as_of: null, pulled_at: null })).not.toContain("was issued on");
  });

  it("phrases a single object and an all-Starlink set", () => {
    const one = {
      ...empty,
      counts: { ...empty.counts, payload: 1, starlink: 1 },
      rows: [base.rows[0]],
    };
    expect(soonLead(one)).toBe(
      "Space-Track predicts that 1 object will reenter by December 13: 1 payload. " +
        "The payload is a Starlink satellite.",
    );
  });

  it("uses no en or em dashes in its copy", () => {
    expect(html(base)).not.toMatch(/[\u2013\u2014]/);
  });
});

/** The panels print a few names; the page has every object (views/Reentries.tsx). */
describe("the way to the page with every prediction", () => {
  const link = (text: string) => `<a class="story__more" href="/reentries">${text}</a>`;

  it("starts at both of the Overview's panels on reentries", () => {
    expect(html(base)).toContain(link("All predicted reentries, week by week"));
    const down = renderToStaticMarkup(
      <StaticRouter location="/">
        <ComingDown s={stories as unknown as StoriesResponse} />
      </StaticRouter>,
    );
    expect(down).toContain(link("What is predicted to come down next"));
  });

  it("is not offered under an empty set, which the panel has already said", () => {
    expect(html(empty)).not.toContain("/reentries");
  });
});

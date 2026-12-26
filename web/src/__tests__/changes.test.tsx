// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { StaticRouter } from "react-router-dom/server";
import { WhatChanged, changedLead, changedTitle } from "../components/Stories";
import { Overview } from "../views/Overview";
import * as client from "../api/client";
import type { ChangesFeed, ChangesResponse, StoriesResponse } from "../api/types";
import changesFixture from "../api/fixtures/changes.json";
import storiesFixture from "../api/fixtures/stories.json";

const base = changesFixture as ChangesResponse; // as of 2026-10-16
const none = { total: 0, payloads: 0, rows: [] };
const quiet: ChangesResponse = {
  ...base,
  cataloged: none,
  renamed: none,
  status: none,
  reentered: none,
};

const html = (c: ChangesResponse, today = "2026-10-16") =>
  renderToStaticMarkup(
    <StaticRouter location="/">
      <WhatChanged c={c} today={today} />
    </StaticRouter>,
  );

/** The fixture's feeds, one of them changed. */
const withFeed = (
  c: ChangesResponse,
  source: ChangesFeed["source"],
  change: Partial<ChangesFeed>,
): ChangesResponse => ({
  ...c,
  feeds: c.feeds.map((f) => (f.source === source ? { ...f, ...change } : f)),
});

describe("the title", () => {
  it("says last night on the day of the read and the day after", () => {
    expect(changedTitle(base, "2026-10-16")).toBe("What changed last night");
    expect(changedTitle(base, "2026-10-17")).toBe("What changed last night");
  });
  it("names the day once the read is older than that", () => {
    expect(changedTitle(base, "2026-10-18")).toBe("What changed on October 16");
    expect(changedTitle(base, "2027-01-03")).toBe("What changed on October 16, 2026");
  });
  it("names the read before it when a night without one lies between them", () => {
    const back = withFeed(withFeed(base, "satcat", { since: "2026-10-09" }), "gcat", {
      since: "2026-10-08",
    });
    expect(changedTitle(back, "2026-10-16")).toBe("What changed since October 9");
    // one catalog that was read all along keeps the title, and the note dates the other
    const one = withFeed(base, "gcat", { since: "2026-10-08" });
    expect(changedTitle(one, "2026-10-16")).toBe("What changed last night");
    expect(html(one)).toContain("GCAT (October 16, before that October 8)");
  });
  it("does not take its dates from a catalog that is left out", () => {
    const c = withFeed(base, "gcat", { since: "2026-10-01", left_out: "bulk" });
    const alone = withFeed(c, "satcat", { since: null });
    expect(changedTitle(alone, "2026-10-16")).toBe("What changed last night");
  });
});

describe("the lead", () => {
  // Not "4 reentries": the group also takes a landing on the Moon and a breakup in orbit, whose
  // wreck mostly stays there. The object's own page tells which it was.
  it("counts every group", () => {
    expect(changedLead(base)).toBe(
      "The catalogs read on October 16 brought 38 new objects, 3 new names, 3 changes of status and word of 4 objects that came down or broke up.",
    );
  });
  it("names each day on which one of them was read", () => {
    const late = withFeed(base, "satcat", { as_of: "2026-10-14" });
    expect(changedLead(late)).toMatch(/^The catalogs read on October 14 and October 16 brought 38 new/);
    const reload = withFeed(base, "satcat", { as_of: "2026-10-14", left_out: "bulk" });
    expect(changedLead(reload)).toMatch(/^The catalogs read on October 16 brought 38 new/);
  });
  it("says one in the singular and leaves out what did not happen", () => {
    const one = { total: 1, payloads: 1 };
    expect(
      changedLead({
        ...quiet,
        cataloged: { ...one, rows: base.cataloged.rows.slice(0, 1) },
        renamed: { ...one, rows: base.renamed.rows.slice(0, 1) },
        status: { ...one, rows: base.status.rows.slice(0, 1) },
        reentered: { ...one, rows: base.reentered.rows.slice(0, 1) },
      }),
    ).toBe(
      "The catalogs read on October 16 brought 1 new object, 1 new name, 1 change of status and word of 1 object that came down or broke up.",
    );
    expect(changedLead({ ...quiet, reentered: base.reentered })).toBe(
      "The catalogs read on October 16 brought word of 4 objects that came down or broke up.",
    );
  });
  it("says so when nothing changed", () => {
    expect(changedLead(quiet)).toBe(
      "SATCAT, GCAT and Space-Track's decay messages brought no new object, name or status on October 16, and nothing came down or broke up.",
    );
  });
  it("says why a catalog is left out, and speaks only for the others", () => {
    const reload = withFeed(quiet, "gcat", { left_out: "bulk", opened: 144052 });
    expect(changedLead(reload)).toBe(
      "SATCAT and Space-Track's decay messages brought no new object, name or status on October 16, and nothing came down or broke up. " +
        "GCAT changed 144,052 values at once. That is a reload rather than news, so none of it is listed.",
    );
    const away = withFeed(base, "gcat", { left_out: "other_night", as_of: "2026-10-13" });
    expect(changedLead(away)).toMatch(
      /4 objects that came down or broke up\. GCAT was last read on October 13, so nothing from it is listed\.$/,
    );
    const both = withFeed(away, "satcat", { left_out: "other_night", as_of: "2026-10-13" });
    expect(changedLead(both)).toMatch(
      /^Space-Track's decay messages read on October 16 brought .* SATCAT and GCAT were last read on October 13, so nothing from them is listed\.$/,
    );
    const messages = withFeed(both, "spacetrack_decay", { left_out: "other_night", as_of: "2026-10-12" });
    expect(changedLead(messages)).toMatch(
      /listed\. Space-Track's decay messages were last read on October 12, so nothing from them is listed\.$/,
    );
  });
  it("says on the page of a night since when these are the changes, if not since the day before", () => {
    const said = (...since: (string | null)[]) =>
      changedLead({ ...base, feeds: base.feeds.map((f, i) => ({ ...f, since: since[i] })) }, true).split("broke up.")[1];
    expect(said("2026-10-15", "2026-10-15", "2026-10-15")).toBe("");
    expect(said(null, null, null)).toBe("");
    expect(said("2026-10-14", "2026-10-14", "2026-10-14")).toBe(" These are the changes since October 14.");
    expect(said("2026-10-15", "2026-10-12", "2026-10-15")).toBe(" From GCAT these are the changes since October 12.");
    expect(said("2026-10-12", "2026-10-15", "2026-10-12")).toBe(
      " From SATCAT and Space-Track's decay messages these are the changes since October 12.",
    );
    expect(said("2026-10-12", "2026-10-10", "2026-10-12")).toBe(
      " From SATCAT and Space-Track's decay messages these are the changes since October 12, from GCAT these are the changes since October 10.",
    );
    // the panel of the Overview has it in its title, and a quiet night brought none
    const late = { ...base, feeds: base.feeds.map((f) => ({ ...f, since: "2026-10-12" })) };
    expect(changedLead(late)).not.toContain("since");
    expect(changedLead({ ...late, cataloged: none, renamed: none, status: none, reentered: none }, true)).not.toContain("since");
  });
  it("claims nothing about a night when every catalog is left out", () => {
    const all = quiet.feeds.reduce(
      (c, f) => withFeed(c, f.source, { left_out: "bulk", opened: 5000 }),
      quiet,
    );
    expect(changedLead(all)).not.toContain("brought");
    expect(changedLead(all)).toMatch(/^SATCAT changed 5,000 values at once\./);
  });
});

describe("the lists", () => {
  it("link every object to its page", () => {
    const out = html(base);
    for (const g of [base.cataloged, base.renamed, base.status, base.reentered]) {
      for (const r of g.rows) expect(out).toContain(`href="/resolver/${r.satellite_id}"`);
    }
  });
  it("say how many there are when they hold only the first", () => {
    const out = html(base);
    expect(out).toMatch(/Newly cataloged <span[^>]*>10 of 38<\/span>/);
    expect(out).toMatch(/Came down or broke up <span[^>]*>4<\/span>/);
  });
  it("date what came down no more exactly than a catalog does", () => {
    const [first] = base.reentered.rows;
    const page = (date: string, decay_precision?: "day" | "month" | "year") =>
      html({ ...quiet, reentered: { total: 1, payloads: 1, rows: [{ ...first, date, decay_precision }] } });
    expect(page("2026-10-01", "day")).toContain("Oct 1<");
    expect(page("2026-10-01")).toContain("Oct 1<"); // from an older API
    expect(page("2026-10-01", "month")).toContain("October 2026<");
    expect(page("2026-01-01", "year")).toContain(">2026<");
    expect(page("2026-01-01", "year")).not.toContain("Jan 1");
  });
  it("show five and fold the rest away, unless that is a single row", () => {
    const page = (n: number) => {
      const host = document.createElement("div");
      const rows = base.cataloged.rows.slice(0, n);
      host.innerHTML = html({ ...quiet, cataloged: { total: n, payloads: n, rows } });
      return host;
    };
    const ten = page(10);
    expect(ten.querySelectorAll("details a")).toHaveLength(5);
    expect(ten.querySelectorAll(".changes a")).toHaveLength(10);
    expect(ten.querySelector("details")?.open).toBe(false);
    expect(ten.querySelector("summary")?.textContent).toBe("5 more: Newly cataloged");
    expect(page(6).querySelector("details")).toBeNull();
    expect(page(6).querySelectorAll(".changes a")).toHaveLength(6);
  });
  it("tell two objects with one name apart in the link itself", () => {
    const host = document.createElement("div");
    const [first] = base.cataloged.rows;
    const rows = [first, { ...first, satellite_id: 1, cospar_id: "2026-232A" }];
    host.innerHTML = html({ ...quiet, cataloged: { total: 2, payloads: 2, rows } });
    expect([...host.querySelectorAll(".changes a")].map((a) => a.textContent)).toEqual([
      "OBJECT A 2026-234A",
      "OBJECT A 2026-232A",
    ]);
  });
  it("say what each thing was before", () => {
    const out = html(base);
    expect(out).toContain("was OBJECT A");
    expect(out).toContain("was active");
    expect(out).toContain("no status before");
  });
  it("give the year of a launch or a reentry that was not this year", () => {
    const old = {
      ...quiet,
      cataloged: {
        total: 1,
        payloads: 0,
        rows: [
          {
            satellite_id: 9,
            name: "SL-4 R/B",
            cospar_id: "1978-104B",
            object_type: "ROCKET_BODY",
            launched: "1978-11-03",
          },
        ],
      },
    };
    const out = html(old);
    expect(out).toContain("Nov 3, 1978");
    expect(out).toContain("1978-104B, rocket body");
    expect(html(base)).toContain("Oct 14<");
  });
  it("lead to every other night", () => {
    expect(html(base)).toContain('<a class="story__more" href="/changes">');
  });
  it("are left out when they are empty", () => {
    const out = html({ ...quiet, renamed: base.renamed });
    expect(out).toContain("Renamed");
    expect(out).not.toMatch(/Newly cataloged <span|Status changed|Came down/);
  });

  it("are explained only when there is one", () => {
    const note = "Payloads come first in each list.";
    const renamed = html({ ...quiet, renamed: base.renamed });
    expect(renamed).toContain(note);
    expect(renamed).not.toContain("Newly cataloged means");
    expect(html({ ...quiet, cataloged: base.cataloged })).toContain("Newly cataloged means");
    const out = html(quiet);
    expect(out).not.toContain(note);
    expect(out).toContain("compared with an earlier one: SATCAT (October 16)");
  });

  it("say when the read before was, if not the day before", () => {
    const note = (since: string) => html(withFeed(quiet, "gcat", { since })).split("earlier one: ")[1];
    expect(note("2026-10-15")).toMatch(/, GCAT \(October 16\)/);
    expect(note("2026-10-14")).toMatch(/, GCAT \(October 16, before that October 14\)/);
  });
});

/* ---- on the Overview ------------------------------------------------------------------------- */

describe("on the Overview", () => {
  let root: Root;
  let host: HTMLDivElement;

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-10-17T06:00:00Z") });
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    vi.spyOn(client, "getStories").mockResolvedValue(storiesFixture as unknown as StoriesResponse);
    // the other panels are not under test, and an endpoint that fails leaves them empty
    for (const name of [
      "getStats",
      "getAuditSummary",
      "getCongestion",
      "getEnvironment",
      "getUpcomingReentries",
    ] as const) {
      vi.spyOn(client, name).mockRejectedValue(new Error("not under test"));
    }
    host = document.body.appendChild(document.createElement("div"));
    root = createRoot(host);
  });
  afterEach(async () => {
    await act(async () => root.unmount());
    host.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  const titles = async () => {
    await act(async () =>
      root.render(
        <MemoryRouter>
          <Overview />
        </MemoryRouter>,
      ),
    );
    return [...host.querySelectorAll(".panel__title")].map((t) => t.textContent);
  };

  it("stands under the latest launches", async () => {
    vi.spyOn(client, "getChanges").mockResolvedValue(base);
    const shown = await titles();
    expect(shown.slice(shown.indexOf("Latest launches"), -1).slice(0, 3)).toEqual([
      "Latest launches",
      "Coming down",
      "What changed last night",
    ]);
  });
  it.each([
    ["an API that does not have it yet", () => Promise.reject(new Error("404"))],
    ["a database no catalog was read into", () => Promise.resolve({ ...quiet, as_of: null, feeds: [] })],
  ])("is left out with %s", async (_, answer) => {
    vi.spyOn(client, "getChanges").mockImplementation(answer);
    const shown = await titles();
    expect(shown).toContain("Latest launches");
    expect(shown.filter((t) => t?.startsWith("What changed"))).toEqual([]);
  });
});

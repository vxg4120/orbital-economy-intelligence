import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/** Offline, the operators follow the rules of api/routers/operators.py. */
describe("the offline operators", () => {
  let api: typeof import("../api/client");
  beforeEach(async () => {
    vi.stubEnv("VITE_API_MOCK", "1");
    vi.resetModules();
    api = await import("../api/client");
  });
  afterEach(() => vi.unstubAllEnvs());

  const found = async (q: string) =>
    (await api.getOperators(100, 0, "fleet", q)).rows.map((r) => [r.canonical_name, r.matched_alias]);

  it("are found by either name of the page, and by another spelling, which is given", async () => {
    expect(await found(" spacex ")).toEqual([["SpaceX", null]]);
    expect(await found("satellite network")).toEqual([["Zhongguo Weixing Wangluo Jituan YG", null]]);
    expect(await found("satnet")).toEqual([["Zhongguo Weixing Wangluo Jituan YG", "China SatNet"]]);
    expect(await found("spáçéx")).toEqual([["SpaceX", null]]);
    expect(await found("nobody")).toEqual([]);
  });

  it("count what a search found, not the whole league", async () => {
    const { total, with_fleet, with_on_orbit } = await api.getOperators(100, 0, "fleet", "oneweb");
    expect([total, with_fleet, with_on_orbit]).toEqual([1, 0, 0]);
  });

  it("sort by the name that is printed", async () => {
    const { rows } = await api.getOperators(100, 0, "name");
    const names = rows.map((r) => r.canonical_name);
    // "China Satellite Network Group", so ahead of Eutelsat
    expect(names.indexOf("Zhongguo Weixing Wangluo Jituan YG")).toBeLessThan(names.indexOf("Eutelsat"));
  });

  it("have pages whose numbers add up", async () => {
    const sum = (counts: Record<string, number>) => Object.values(counts).reduce((a, b) => a + b, 0);
    for (const row of (await api.getOperators(100, 0, "fleet")).rows) {
      const d = await api.getOperator(row.operator_id);
      const { fleet_total, fleet_on_orbit, fleet_active } = d.operator;
      expect([row.canonical_name, fleet_total, fleet_on_orbit, fleet_active]).toEqual([
        row.canonical_name, row.fleet_total, row.fleet_on_orbit, row.fleet_active,
      ]);
      expect(sum(d.fleet_by_status)).toBe(fleet_total);
      expect(sum(d.fleet_by_regime)).toBe(fleet_on_orbit);
    }
  });

  it("list a fleet newest launch first, by status and in pages", async () => {
    const page = async (status: string, limit: number, offset: number) => {
      const { rows, total } = await api.getOperatorSatellites(1, status, limit, offset);
      return [total, ...rows.map((r) => `${r.launch_date} ${r.canonical_status}`)];
    };
    expect(await page("", 3, 0)).toEqual([8, "2024-06-08 ACTIVE", "2024-06-08 ACTIVE", "2024-06-08 DECAYED"]);
    expect(await page("DECAYED", 2, 2)).toEqual([4, "2013-09-29 DECAYED", "2010-12-08 DECAYED"]);
    expect(await page("GRAVEYARD", 3, 0)).toEqual([0]);
  });
});

/** What the real client asks for. An API that predates the search ignores the name it does not
    know, so it is only sent when there is something to search for. */
describe("the calls to the API", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("name the search, the status and the page", async () => {
    vi.resetModules();
    const { getOperators, getOperatorSatellites } = await import("../api/client");
    const asked: string[] = [];
    vi.stubGlobal("fetch", async (url: string) => {
      asked.push(url);
      return new Response('{"rows":[],"total":0}');
    });
    await getOperators(100, 0, "fleet");
    await getOperators(100, 100, "name", "AT&T 5%");
    await getOperatorSatellites(1, "", 50, 0);
    await getOperatorSatellites(1, "DECAYED", 50, 100);
    expect(asked).toEqual([
      "/api/operators?limit=100&offset=0&sort=fleet",
      "/api/operators?limit=100&offset=100&sort=name&q=AT%26T+5%25",
      "/api/operators/1/satellites?limit=50&offset=0",
      "/api/operators/1/satellites?limit=50&offset=100&status=DECAYED",
    ]);
  });
});
